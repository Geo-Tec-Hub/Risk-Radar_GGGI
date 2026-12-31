import { RouterLink } from '@angular/router';
import { Component, HostListener, OnDestroy, computed, effect, inject, signal } from '@angular/core';
import { Subscription } from 'rxjs';

import { ApiClientService } from '../../core/services/api-client.service';
import { TaxonomyService } from '../../core/services/taxonomy.service';
import { HazardRankService } from '../../core/services/hazard-rank.service';
import { AuthService } from '../../core/services/auth.service';
import { withViewTimeout } from '../../core/services/view-request';
import { ApiError } from '../../core/models/api-error.model';
import { DsDivisionProperties } from '../../core/models/ds-division.model';
import { CoverageSummary, VulnerabilityQuery, VulnerabilityUnit } from '../../core/models/vulnerability.model';
import { CoverageLegendComponent } from './coverage-legend.component';
import { DivisionPanelComponent } from './division-panel.component';
import { FilterBarComponent } from './filter-bar.component';
import { OpenlayersMapComponent } from './openlayers-map.component';
import { LAYER_LABEL, MAP_LAYERS, MapLayer, unitForLayer } from '../../core/models/map-layer.model';

/**
 * Composes the public map screen (SRS §6.5 / Stage 5): filter bar, map,
 * legend and the division detail panel. This is the route target for `/`.
 *
 * `GET /vulnerability` (§9) is served by `backend/app/routers/vulnerability.py`;
 * when it is unreachable the failure is surfaced (FR-5.20), not hidden, and the
 * map still renders every division as `unassessed`, which is the honest state
 * of a system with no reachable scores.
 */
@Component({
  selector: 'app-map-page',
  standalone: true,
  imports: [RouterLink, FilterBarComponent, OpenlayersMapComponent, CoverageLegendComponent, DivisionPanelComponent],
  templateUrl: './map-page.component.html',
  styleUrl: './map-page.component.scss',
})
export class MapPageComponent implements OnDestroy {
  private readonly api = inject(ApiClientService);
  private readonly taxonomyService = inject(TaxonomyService);
  private readonly hazardRanks = inject(HazardRankService);

  readonly query = signal<VulnerabilityQuery>({});
  readonly unitsByCode = signal<ReadonlyMap<string, VulnerabilityUnit>>(new Map());

  /** Which index colours the map (27 Sep 2026): vulnerability, or the same
   * profile's hazard or exposure index. The map, the legend and the coverage
   * counts all read `displayUnits`, so they always describe the same layer. */
  readonly layer = signal<MapLayer>('vulnerability');
  readonly layers = MAP_LAYERS;
  readonly layerLabel = LAYER_LABEL;
  /**
   * Overall hazard (client request, 26 Oct 2026): when the layer is "Overall
   * hazard" the map shows the provincial hazard rank (1-4) of the HAZARD picked
   * in the filter bar - drought, flood or landslide - straight from the client's
   * shapefiles, whatever sector is selected. Rank 0 means no hazard of that
   * kind, so it is drawn as "not applicable", never as the lowest rank. A
   * province with no rows (Sabaragamuwa until its layer arrives) is empty, i.e.
   * unassessed, not rank 0.
   */
  /**
   * HAZARD MAPS ARE TICK BOXES (client NOTED-17): Drought / Flood / Landslide in
   * the Map layers box, independent of the sector. One at a time; while one is
   * ticked it replaces the sector map. It covers the selected province, or the
   * whole country on the national scope or when no province is chosen.
   */
  readonly hazardMap = signal<'drought' | 'flood' | 'landslide' | null>(null);
  /** The layer actually drawn: the ticked hazard map, else the sector map. */
  readonly shownLayer = computed<MapLayer>(() => (this.hazardMap() ? 'hazard' : this.layer()));
  /** Province the hazard map covers, or null for the whole country. */
  private readonly hazardProvince = computed(() =>
    this.query().indexScope === 'national' ? null : this.provinceName());

  onHazardMapChange(h: 'drought' | 'flood' | 'landslide' | null): void {
    this.hazardMap.set(h);
    this.selectedDivision.set(null);
  }

  readonly hazardUnits = computed<ReadonlyMap<string, VulnerabilityUnit>>(() => {
    const out = new Map<string, VulnerabilityUnit>();
    const ranks = this.hazardRanks.ranks();
    const hz = this.hazardMap();
    const province = this.hazardProvince();
    const q = this.query();
    if (!ranks || !hz) return out;
    const key = ({ drought: 'dr', flood: 'fl', landslide: 'ls' } as const)[hz];
    for (const [code, row] of Object.entries(ranks)) {
      if (province && row.p !== province) continue;
      const rank = row[key];
      const band = rank >= 1 && rank <= 4 ? (rank as 1 | 2 | 3 | 4) : null;
      out.set(code, {
        dsCode: code, dsDivision: '', district: '', province: row.p,
        sector: '', subsector: null, hazard: hz as VulnerabilityUnit['hazard'],
        track: 'data', period: q.period ?? '', indexScope: 'provincial',
        state: band ? 'assessed' : 'not_applicable', value: band, band, profileVersion: null,
      });
    }
    return out;
  });
  /** True when the Overall hazard layer is chosen but the province has no rows. */
  readonly hazardLayerMissing = computed(() =>
    !!this.hazardMap() && this.hazardRanks.ranks() !== null && this.hazardUnits().size === 0);

  /**
   * The map opens on the base map only (NOTED-17). An assessment map is drawn
   * once the selection is complete: sector, subsector (where the sector has
   * them), hazard, period, and a province unless the scope is national.
   */
  readonly isComplete = computed(() => {
    const q = this.query();
    if (!q.sector || !q.hazard || !q.period) return false;
    if (q.indexScope !== 'national' && !q.province) return false;
    const sec = this.taxonomyService.taxonomy()?.sectors.find((s) => s.code === q.sector);
    if (sec && sec.subsectors.length > 0 && !q.subsector) return false;
    return true;
  });
  /** Whether any divisions are drawn at all. */
  readonly showDivisions = computed(() => !!this.hazardMap() || this.isComplete());

  readonly displayUnits = computed<ReadonlyMap<string, VulnerabilityUnit>>(() => {
    const layer = this.shownLayer();
    if (layer === 'hazard') return this.hazardUnits();
    if (!this.isComplete()) return new Map();
    const out = new Map<string, VulnerabilityUnit>();
    for (const [k, u] of this.unitsByCode()) out.set(k, unitForLayer(u, layer));
    return out;
  });

  // ---- PDF export ------------------------------------------------------
  readonly exportBusy = signal<'one' | 'all' | null>(null);
  readonly exportError = signal<string | null>(null);
  readonly exportPanelOpen = signal(false);
  readonly exportLayers = signal<Record<MapLayer, boolean>>({
    vulnerability: true, hazard: true, exposure: false,
  });

  constructor() {
    this.hazardRanks.load();
    // The hazard ranks arrive (or the hazard/province changes) after the
    // layer is chosen, so coverage has to follow `displayUnits`, not events.
    effect(() => {
      this.displayUnits();
      this.recomputeCoverage();
    });
  }

  onLayerChange(layer: MapLayer): void {
    this.layer.set(layer);
    this.selectedDivision.set(null);
    this.recomputeCoverage();
  }

  /** Clicking the map outside any division clears the highlight (NOTED-17). */
  onDivisionCleared(): void {
    this.selectedDivision.set(null);
  }

  /** The export panel closes when the user clicks anywhere outside it (NOTED-17). */
  @HostListener('document:click', ['$event'])
  onDocumentClick(event: MouseEvent): void {
    if (!this.exportPanelOpen()) return;
    const t = event.target as HTMLElement | null;
    if (t?.closest('.map-page__export-panel') || t?.closest('.map-page__export-toggle')) return;
    this.exportPanelOpen.set(false);
  }

  toggleExportLayer(layer: MapLayer, on: boolean): void {
    this.exportLayers.update((m) => ({ ...m, [layer]: on }));
  }

  /** The map on screen: this profile, this layer, as a one-page PDF. */
  exportThisMap(): void {
    const q = this.query();
    const hz = this.hazardMap();
    if (hz) {
      // The hazard map on screen (same for every sector).
      // It covers the whole country on the national scope or with no province.
      this.download('one', this.hazardProvince()
        ? { province: q.province, period: q.period, hazard: hz, layers: 'hazard' }
        : { province: 'ALL', indexScope: 'national', period: q.period, hazard: hz, layers: 'hazard' });
      return;
    }
    if (this.isNational()) {
      // NOTED-22/23 item 6: the national map on screen, whole country, one page.
      this.download('one', {
        province: 'ALL', indexScope: 'national', period: q.period,
        track: this.effectiveTrack() ?? q.track,
        sector: q.sector, subsector: q.subsector, hazard: q.hazard, layers: 'vulnerability',
      });
      return;
    }
    this.download('one', {
      province: q.province, period: q.period, track: this.effectiveTrack() ?? q.track,
      sector: q.sector, subsector: q.subsector, hazard: q.hazard,
      layers: this.layer(),
    });
  }

  /** Every map of the province, or of the whole country, for the chosen layers. */
  exportAllMaps(): void {
    const q = this.query();
    const layers = (['vulnerability', 'hazard'] as MapLayer[]).filter((l) => this.exportLayers()[l]);
    if (!layers.length) {
      this.exportError.set('Choose at least one layer to export.');
      return;
    }
    if (this.isNational()) {
      // The national series: the drought, flood and landslide hazard maps, then
      // one page per sector x hazard (NOTED-24 item 3.1; hazards 31 Dec 2026).
      this.download('all', { province: 'ALL', indexScope: 'national', period: q.period,
                             track: this.effectiveTrack() ?? q.track, layers: layers.join(',') });
      return;
    }
    // General users print the FINAL maps: expert where it exists, else official,
    // decided per map by the API (track=final).
    const track = this.isGeneralUser() && q.track === 'expert' ? 'final' : q.track;
    this.download('all', { province: q.province, period: q.period, track, layers: layers.join(',') });
  }

  private download(kind: 'one' | 'all', params: Record<string, string | undefined>): void {
    if (!params['province'] || !params['period']) return;
    this.exportBusy.set(kind);
    this.exportError.set(null);
    this.api.downloadMapsPdf(params).subscribe({
      next: (res) => {
        const cd = res.headers.get('Content-Disposition') ?? '';
        const name = /filename="?([^";]+)"?/.exec(cd)?.[1] ?? 'Climatica_maps.pdf';
        const url = URL.createObjectURL(res.body as Blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = name;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 2000);
        this.exportBusy.set(null);
        if (kind === 'all') this.exportPanelOpen.set(false);
      },
      error: async (err) => {
        // The error body of a blob request is itself a Blob.
        let msg = err?.message ?? 'The PDF could not be produced.';
        try {
          const text = await (err?.error as Blob)?.text?.();
          if (text) msg = JSON.parse(text).detail ?? msg;
        } catch { /* keep the generic message */ }
        this.exportError.set(msg);
        this.exportBusy.set(null);
      },
    });
  }
  readonly selectedDivision = signal<DsDivisionProperties | null>(null);

  /**
   * Sidebar width, drag-resizable via the handle between map and panel
   * (2026-09-18, Milinda). Persisted per-browser in localStorage -- a
   * remembered layout preference, not app state, so it is read/written
   * defensively (private browsing, blocked storage) rather than trusted.
   */
  private static readonly SIDEBAR_MIN = 260;
  private static readonly SIDEBAR_DEFAULT = 320;
  private static readonly SIDEBAR_STORAGE_KEY = 'rr-sidebar-width';
  private resizingSidebar = false;

  readonly sidebarWidth = signal<number>(this.loadSidebarWidth());

  readonly resultsLoading = signal(false);
  readonly resultsError = signal<string | null>(null);

  /**
   * The in-flight results request, cancelled when a newer one starts. Without
   * this a slow response to an OLD filter selection could land last and paint
   * the wrong profile's scores under the new labels (QA 26 Sep 2026).
   */
  private resultsRequest?: Subscription;

  /**
   * Count of boundaries actually drawn, from the stopgap GeoJSON asset --
   * NOT the authoritative division count, and never to be presented as one.
   * It is the *drawable* count (SRS §5.1) and it runs low against the register
   * by however many divisions are boundary-pending: two since the Kalmunai
   * split (Stage 1.14, O-2), more once O-12's divisions are registered.
   * Only used below to build a fallback coverage statement when /coverage
   * is unreachable (which is always, today). Once Stage 2's catalogue
   * endpoint exists, replace this with `ReferenceDataService.getDivisionCoverage()`
   * and stop deriving "total" from what merely rendered on screen.
   */
  readonly divisionTotal = signal(0);
  readonly boundaryError = signal<string | null>(null);

  readonly coverage = signal<CoverageSummary | null>(null);

  /**
   * Divisions that hold a value for every weighted variable of the active
   * profile version but have no score for it yet -- the `pending` state the
   * API emits after a weights save (new version, results not yet recomputed).
   * Surfaced as a notice, not an error: the data is present, the scores are
   * simply not computed for the new version.
   */
  readonly pendingCount = computed(() => this.coverage()?.pending ?? 0);

  /**
   * The province NAME the boundary asset carries, resolved from the province
   * CODE the filter emits. The two are not interchangeable: the API keys on
   * codes (CEN) and ds_divisions.simplified.geojson carries names (Central).
   */
  readonly provinceName = computed(() => {
    const code = this.query().province;
    if (!code) return null;
    return this.taxonomyService.taxonomy()?.provinces.find((p) => p.code === code)?.name ?? null;
  });

  onQueryChange(query: VulnerabilityQuery): void {
    this.query.set(query);
    this.selectedDivision.set(null);
    if (!this.isComplete()) {
      // Base map only until the selection is complete -- no request, no error.
      this.resultsRequest?.unsubscribe();
      this.resultsError.set(null);
      this.resultsLoading.set(false);
      this.unitsByCode.set(new Map());
      this.recomputeCoverage();
      return;
    }
    this.refresh(query);
  }

  /** An expert/community score was just saved: re-read the map, keep the selection. */
  onAssessmentSaved(): void {
    if (this.isComplete()) this.refresh(this.query());
  }

  /** Esc clears the selected division (QA, 2 Oct 2026). Ignored while typing
   * in a field -- Esc there should not throw away a half-filled assessment. */
  @HostListener('document:keydown.escape', ['$event'])
  onEscape(event: Event): void {
    const t = event.target as HTMLElement | null;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
    if (this.selectedDivision()) this.selectedDivision.set(null);
  }

  onDivisionSelected(division: DsDivisionProperties): void {
    this.selectedDivision.set(division);
    // Re-read the map whenever a division is opened (NOTED-19): a change
    // approved elsewhere -- by the provincial administrator, in another
    // browser -- otherwise left the colours stale while the panel was current.
    this.quietRefresh();
  }

  onBoundariesLoaded(count: number): void {
    this.divisionTotal.set(count);
  }

  onBoundariesFailed(message: string): void {
    this.boundaryError.set(message);
  }

  /** Leaves at least this much width for the map itself, however wide the window. */
  private sidebarMax(): number {
    return Math.max(MapPageComponent.SIDEBAR_MIN, window.innerWidth - 360);
  }

  private loadSidebarWidth(): number {
    try {
      const stored = Number(localStorage.getItem(MapPageComponent.SIDEBAR_STORAGE_KEY));
      if (Number.isFinite(stored) && stored >= MapPageComponent.SIDEBAR_MIN) {
        return Math.min(stored, this.sidebarMax());
      }
    } catch {
      // Private window, blocked storage, etc. -- fall through to the default.
    }
    return MapPageComponent.SIDEBAR_DEFAULT;
  }

  onSidebarResizeStart(event: PointerEvent): void {
    event.preventDefault();
    this.resizingSidebar = true;
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  onSidebarResizeMove(event: PointerEvent): void {
    if (!this.resizingSidebar) return;
    // The sidebar sits on the right edge, so its width is the distance from
    // the pointer to the right edge of the viewport.
    const width = Math.min(
      this.sidebarMax(),
      Math.max(MapPageComponent.SIDEBAR_MIN, window.innerWidth - event.clientX),
    );
    this.sidebarWidth.set(width);
  }

  onSidebarResizeEnd(event: PointerEvent): void {
    if (!this.resizingSidebar) return;
    this.resizingSidebar = false;
    (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
    try {
      localStorage.setItem(MapPageComponent.SIDEBAR_STORAGE_KEY, String(this.sidebarWidth()));
    } catch {
      // Not persisted this session -- the drag itself still worked.
    }
  }

  /** The national index is one map of the whole country (NOTED-14). */
  readonly isNational = computed(() => this.query().indexScope === 'national');

  /** What the map draws: one province, or every division on the national index. */
  readonly mapProvince = computed(() =>
    this.hazardMap() ? this.hazardProvince() : (this.isNational() ? null : this.provinceName()));

  /**
   * FINAL MAP FOR GENERAL USERS (client NOTED-15). Anyone who is not an admin
   * or an expert opens on the Expert map; where no expert map exists yet for
   * the selection, the Official map is shown instead and a note says so.
   * Admins and experts see exactly the track they chose -- an expert needs the
   * empty expert map to enter figures. Decided per whole map, never per
   * division: mixing two tracks' scales on one map would mislead.
   */
  readonly auth = inject(AuthService);
  readonly isGeneralUser = computed(() => !this.auth.hasRole('admin') && !this.auth.hasRole('expert'));
  /** The track actually on screen (differs from the filter only after a fallback). */
  readonly effectiveTrack = signal<VulnerabilityQuery['track']>(undefined);
  /** NOTED-20: on the Expert track, people who may assess can open 'sector not present' divisions. */
  readonly canEditAbsent = computed(() => {
    const t = this.effectiveTrack() ?? this.query().track;
    return t === 'expert' && (this.auth.hasRole('expert') || this.auth.hasRole('admin') || this.auth.hasRole('province_admin'));
  });
  readonly fellBack = signal(false);

  /** The panel asks for one division; on the national map the API finds the
   * division's own province from its code. */
  readonly panelQuery = computed<VulnerabilityQuery>(() => {
    const q = { ...this.query(), track: this.effectiveTrack() ?? this.query().track };
    return this.isNational() ? { ...q, province: 'ALL' } : q;
  });

  /** Re-read the results without the loading state, when nothing else is loading. */
  private quietRefresh(): void {
    if (!this.isComplete() || this.resultsLoading()) return;
    let q = this.query();
    if (q.indexScope === 'national') q = { ...q, province: 'ALL' };
    else if (this.effectiveTrack() && this.effectiveTrack() !== q.track) q = { ...q, track: this.effectiveTrack() };
    this.api.getVulnerability(q).pipe(withViewTimeout()).subscribe({
      next: (units) => {
        this.unitsByCode.set(new Map(units.map((u) => [u.dsCode, u])));
        this.recomputeCoverage();
      },
      error: () => { /* keep what is on screen */ },
    });
  }

  /** And once a minute while the page is visible, so the map follows approvals. */
  private readonly ticker = setInterval(() => {
    if (typeof document !== 'undefined' && document.visibilityState === 'visible') this.quietRefresh();
  }, 60_000);

  ngOnDestroy(): void {
    clearInterval(this.ticker);
  }

  private refresh(query: VulnerabilityQuery): void {
    this.resultsRequest?.unsubscribe();
    this.resultsLoading.set(true);
    this.resultsError.set(null);
    this.fellBack.set(false);
    this.effectiveTrack.set(query.track);
    if (query.indexScope === 'national') query = { ...query, province: 'ALL' };
    const fallback = this.isGeneralUser() && query.track === 'expert' && query.indexScope !== 'national';

    this.resultsRequest = this.api.getVulnerability(query).pipe(withViewTimeout()).subscribe({
      next: (units) => {
        if (fallback && !units.some((u) => u.state === 'assessed' || u.state === 'not_applicable')) {
          this.fellBack.set(true);
          this.effectiveTrack.set('data');
          this.refreshOfficial({ ...query, track: 'data' });
          return;
        }
        this.unitsByCode.set(new Map(units.map((u) => [u.dsCode, u])));
        this.resultsLoading.set(false);
        this.recomputeCoverage();
      },
      error: (err: ApiError) => {
        this.resultsError.set(err.message);
        this.resultsLoading.set(false);
        // No results reachable -- every division stays unassessed, which
        // is the truthful default (NFR-10), not an empty/stale view.
        this.unitsByCode.set(new Map());
        this.recomputeCoverage();
      },
    });
  }

  /** The Official map, after a general user's Expert map turned out empty. */
  private refreshOfficial(query: VulnerabilityQuery): void {
    this.resultsRequest = this.api.getVulnerability(query).pipe(withViewTimeout()).subscribe({
      next: (units) => {
        this.unitsByCode.set(new Map(units.map((u) => [u.dsCode, u])));
        this.resultsLoading.set(false);
        this.recomputeCoverage();
      },
      error: (err: ApiError) => {
        this.resultsError.set(err.message);
        this.resultsLoading.set(false);
        this.unitsByCode.set(new Map());
        this.recomputeCoverage();
      },
    });
  }

  /**
   * Coverage is counted from the RESULTS, not from the boundaries on screen.
   *
   * It used to derive `total` from however many polygons the GeoJSON asset
   * happened to render -- 340 nationally -- while the units belong to one
   * province, so a 41-division province reported 41 assessed of 340 and the
   * statement read as 12% coverage of a complete province. The API returns one
   * unit per division of the province, scored or not, which is exactly the
   * denominator the statement needs.
   */
  private recomputeCoverage(): void {
    const units = Array.from(this.displayUnits().values());
    if (units.length === 0) {
      this.coverage.set(null);
      return;
    }
    const assessed = units.filter((u) => u.state === 'assessed').length;
    const pending = units.filter((u) => u.state === 'pending').length;
    const notApplicable = units.filter((u) => u.state === 'not_applicable').length;
    this.coverage.set({
      assessed,
      pending,
      notApplicable,
      unassessed: units.length - assessed - pending - notApplicable,
      total: units.length,
    });
  }
}
