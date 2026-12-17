import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { NationalMapSetting, NationalMapSettingKind } from '../../core/models/national-map-setting.model';
import { NationalMapSettingsService } from '../../core/services/national-map-settings.service';
import { TaxonomyService } from '../../core/services/taxonomy.service';

const KIND_LABEL: Record<NationalMapSettingKind, string> = {
  hidden: 'National map withheld',
  not_assessed: 'Not assessed',
  not_applicable: 'Not applicable',
};

/**
 * National map settings (client NOTED-22/23 items 3 and 7), super administrator.
 *
 * Withhold a sector's national map until its data is complete (Inland Fishery
 * and Vegetable & OFC exist in Central only; Tourism has too little data), and
 * label provinces that have no profile for a scope as "Not assessed" or "Not
 * applicable" instead of plain grey. Withholding is a switch: the national
 * index is still computed, and removing the row shows the map again.
 */
@Component({
  selector: 'app-admin-national-maps',
  standalone: true,
  imports: [FormsModule],
  styleUrl: './admin-shared.scss',
  template: `
  <section class="adm">
    <h2>National map settings</h2>
    <p class="adm__hint">
      Withhold a sector's national map until its data is complete, or label a province that has no
      profile for a sector as "Not assessed" or "Not applicable" on the national map. Provincial maps are
      not affected. Remove a row to undo it.
    </p>

    <form class="adm__form" (ngSubmit)="add()">
      <label>Setting
        <select [(ngModel)]="kind" name="kind">
          <option value="hidden">National map withheld</option>
          <option value="not_assessed">Province: Not assessed</option>
          <option value="not_applicable">Province: Not applicable</option>
        </select>
      </label>
      <label>Sector
        <select [ngModel]="sector()" (ngModelChange)="sector.set($event); subsector = ''" name="sector" required>
          <option value="">Select…</option>
          @for (s of sectors(); track s.code) { <option [value]="s.code">{{ s.name }}</option> }
        </select>
      </label>
      <label>Subsector
        <select [(ngModel)]="subsector" name="subsector">
          <option value="">All subsectors</option>
          @for (s of subsectors(); track s.code) { <option [value]="s.code">{{ s.name }}</option> }
        </select>
      </label>
      <label>Hazard
        <select [(ngModel)]="hazard" name="hazard">
          <option value="">All hazards</option>
          @for (h of hazards(); track h.code) { <option [value]="h.code">{{ h.name }}</option> }
        </select>
      </label>
      @if (kind !== 'hidden') {
        <label>Province
          <select [(ngModel)]="province" name="province" required>
            <option value="">Select…</option>
            @for (p of provinces(); track p.code) { <option [value]="p.code">{{ p.name }}</option> }
          </select>
        </label>
      }
      <label>Note <input [(ngModel)]="note" name="note" maxlength="300" placeholder="Why (shown to map users)" /></label>
      <div>
        <button class="adm__btn" type="submit"
                [disabled]="busy() || !sector() || (kind !== 'hidden' && !province)">Add</button>
      </div>
    </form>
    @if (error(); as e) { <p class="adm__error" role="alert">{{ e }}</p> }

    @if (settings().length === 0) {
      <p class="adm__muted">No settings: every national map is shown and no province is labelled.</p>
    } @else {
      <table class="adm__table">
        <thead><tr><th>Setting</th><th>Sector</th><th>Subsector</th><th>Hazard</th><th>Province</th><th>Note</th><th></th></tr></thead>
        <tbody>
          @for (s of settings(); track s.id) {
            <tr>
              <td>{{ label(s) }}</td>
              <td>{{ s.sectorName }}</td>
              <td>{{ s.subsectorName ?? 'All' }}</td>
              <td>{{ s.hazard ?? 'All' }}</td>
              <td>{{ s.provinceName ?? 'Whole country' }}</td>
              <td>{{ s.note ?? '' }}</td>
              <td><button class="adm__btn adm__btn--danger" type="button" [disabled]="busy()" (click)="remove(s)">Remove</button></td>
            </tr>
          }
        </tbody>
      </table>
    }
  </section>`,
})
export class AdminNationalMapsComponent implements OnInit {
  private readonly service = inject(NationalMapSettingsService);
  private readonly taxonomyService = inject(TaxonomyService);

  readonly settings = this.service.settings;
  readonly sectors = computed(() => this.taxonomyService.taxonomy()?.sectors ?? []);
  readonly hazards = computed(() => this.taxonomyService.taxonomy()?.hazards ?? []);
  readonly provinces = computed(() => this.taxonomyService.taxonomy()?.provinces ?? []);
  readonly sector = signal('');
  readonly subsectors = computed(() =>
    this.sectors().find((s) => s.code === this.sector())?.subsectors ?? []);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);

  kind: NationalMapSettingKind = 'hidden';
  subsector = '';
  hazard = '';
  province = '';
  note = '';

  ngOnInit(): void {
    this.taxonomyService.load();
    this.service.load(true);
  }

  label(s: NationalMapSetting): string { return KIND_LABEL[s.setting]; }

  add(): void {
    this.busy.set(true); this.error.set(null);
    this.service.add({
      setting: this.kind, sector: this.sector(), subsector: this.subsector || null,
      hazard: this.hazard || null, province: this.kind === 'hidden' ? null : this.province || null,
      note: this.note.trim() || null,
    }).subscribe({
      next: () => { this.busy.set(false); this.note = ''; },
      error: (e) => { this.busy.set(false); this.error.set(e?.error?.detail ?? 'Not saved.'); },
    });
  }

  remove(s: NationalMapSetting): void {
    this.busy.set(true); this.error.set(null);
    this.service.remove(s.id).subscribe({
      next: () => this.busy.set(false),
      error: (e) => { this.busy.set(false); this.error.set(e?.error?.detail ?? 'Not removed.'); },
    });
  }
}
