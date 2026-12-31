import { Component, effect, inject, input, output, signal } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Subscription } from 'rxjs';

import { ApiClientService } from '../../core/services/api-client.service';
import { withViewTimeout } from '../../core/services/view-request';
import { ApiError } from '../../core/models/api-error.model';
import { DsDivisionProperties } from '../../core/models/ds-division.model';
import { NationalOverrideChange, VulnerabilityComposition, VulnerabilityQuery } from '../../core/models/vulnerability.model';
import { AssessmentResult } from '../../core/models/assessment.model';
import { AuthService } from '../../core/services/auth.service';
import { AssessmentFormComponent } from './assessment-form.component';
import { NationalEntryComponent } from './national-entry.component';

/**
 * FR-5.9/5.10/5.26: full score composition for the selected division.
 * Identity (name, district, province) comes straight off the clicked
 * boundary feature and always renders. The composition itself depends on
 * `GET /vulnerability/{unit}` (§9, `backend/app/routers/vulnerability.py`
 * `composition()`), built 2026-09-18 -- previously stubbed, always 404.
 */
@Component({
  selector: 'app-division-panel',
  standalone: true,
  imports: [DatePipe, DecimalPipe, FormsModule, AssessmentFormComponent, NationalEntryComponent],
  templateUrl: './division-panel.component.html',
  styleUrl: './division-panel.component.scss',
})
export class DivisionPanelComponent {
  private readonly api = inject(ApiClientService);
  readonly auth = inject(AuthService);

  /** Fired after an expert/community assessment is saved, so the map re-reads. */
  readonly assessmentSaved = output<AssessmentResult>();

  readonly division = input<DsDivisionProperties | null>(null);
  readonly query = input.required<VulnerabilityQuery>();

  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly composition = signal<VulnerabilityComposition | null>(null);

  /** Cancelled when a newer composition is requested, so a slow earlier one
   * cannot overwrite a later selection's panel (QA 26 Sep 2026). */
  private request?: Subscription;
  private lastChangeRequest?: Subscription;

  constructor() {
    effect(() => {
      const division = this.division();
      const query = this.query();
      if (!division) {
        this.composition.set(null);
        this.error.set(null);
        return;
      }
      this.loadComposition(division.ds_code, query);
    });
  }

  onAssessmentSaved(result: AssessmentResult): void {
    const division = this.division();
    if (division) this.loadComposition(division.ds_code, this.query(), true);
    this.assessmentSaved.emit(result);
  }

  // ---- National H x E override (NOTED-22/23 item 4), super administrator ----
  /** Fired after the national H x E is set or removed, so the map re-reads. */
  readonly nationalChanged = output<void>();
  readonly overrideBusy = signal(false);
  readonly overrideMsg = signal<string | null>(null);
  // Signals, not plain fields: the app runs without zone.js, so a plain field
  // changed by typing did not re-evaluate the Save button's [disabled] and it
  // stayed greyed out (client, 20 Dec 2026).
  readonly overrideValue = signal<number | null>(null);
  readonly overrideNote = signal('');
  /** The change Undo would reverse; null when there is nothing to undo. */
  readonly lastChange = signal<NationalOverrideChange | null>(null);

  /** Save is allowed once a number and a reason (3+ characters) are entered. */
  canSaveOverride(): boolean {
    const v = this.overrideValue();
    return !this.overrideBusy() && v !== null && !Number.isNaN(v) &&
      this.overrideNote().trim().length >= 3;
  }

  /** National Expert map: experts enter one index value there, so the panel
   * shows that value and who is behind it, not H, E and their variables. */
  isNationalExpert(): boolean {
    const q = this.query();
    return q.indexScope === 'national' && q.track === 'expert';
  }

  onNationalEntryChanged(): void {
    const division = this.division();
    if (division) this.loadComposition(division.ds_code, this.query(), true);
    this.nationalChanged.emit();
  }

  /** The override box: national scope, Expert or Final map, scored division, admin. */
  canOverride(c: VulnerabilityComposition): boolean {
    const q = this.query();
    return this.auth.hasRole('admin') && q.indexScope === 'national' &&
      (q.track === 'final' || q.track === 'expert') && c.rawIndex !== null;
  }

  private overrideKey() {
    const q = this.query();
    return { sector: q.sector!, subsector: q.subsector ?? null, hazard: q.hazard!,
             period: q.period!, dsCode: this.division()!.ds_code };
  }

  saveOverride(): void {
    const value = this.overrideValue();
    if (value === null || Number.isNaN(value) || value < 0 || value > 1) {
      this.overrideMsg.set('Enter an H × E between 0 and 1.');
      return;
    }
    this.overrideBusy.set(true); this.overrideMsg.set(null);
    this.api.setNationalOverride({ ...this.overrideKey(), value,
                                   note: this.overrideNote().trim() }).subscribe({
      next: (r) => this.afterOverride(r.refused, 'Saved. The national maps were re-derived.'),
      error: (e) => { this.overrideBusy.set(false); this.overrideMsg.set(this.detail(e, 'Not saved.')); },
    });
  }

  removeOverride(): void {
    this.overrideBusy.set(true); this.overrideMsg.set(null);
    this.api.removeNationalOverride(this.overrideKey()).subscribe({
      next: (r) => this.afterOverride(r.refused, 'Removed. The calculated H × E is used again.'),
      error: (e) => { this.overrideBusy.set(false); this.overrideMsg.set(this.detail(e, 'Not removed.')); },
    });
  }

  undoOverride(change: NationalOverrideChange): void {
    this.overrideBusy.set(true); this.overrideMsg.set(null);
    this.api.undoNationalOverride({ ...this.overrideKey(), changeId: change.id }).subscribe({
      next: (r) => this.afterOverride(r.refused, change.previousValue === null
        ? 'Undone. The calculated H × E is used again.'
        : `Undone. H × E is back to ${change.previousValue}.`),
      error: (e) => {
        this.overrideBusy.set(false);
        this.overrideMsg.set(this.detail(e, 'Not undone.'));
        // Someone else may have changed it: show the current value and change.
        const division = this.division();
        if (division) this.loadComposition(division.ds_code, this.query(), true);
      },
    });
  }

  /** Read quietly: without it the Undo button is simply not offered. */
  private loadLastChange(c: VulnerabilityComposition): void {
    if (!this.canOverride(c)) return;
    this.lastChangeRequest = this.api.getLastNationalChange(this.overrideKey()).subscribe({
      next: (change) => this.lastChange.set(change),
      error: () => this.lastChange.set(null),
    });
  }

  private afterOverride(refused: string[], ok: string): void {
    this.overrideBusy.set(false);
    this.overrideMsg.set(refused.length ? ok + ' Note: ' + refused.join('; ') : ok);
    this.overrideValue.set(null);
    this.overrideNote.set('');
    const division = this.division();
    if (division) this.loadComposition(division.ds_code, this.query(), true);
    this.nationalChanged.emit();
  }

  private detail(e: unknown, fallback: string): string {
    const d = (e as { error?: { detail?: unknown } })?.error?.detail;
    if (typeof d === 'string') return d;
    if (Array.isArray(d) && d[0]?.msg) return String(d[0].msg);
    return fallback;
  }

  /** Who could add their own figures here if they switched the Track filter. */
  canContribute(): 'expert' | 'community' | null {
    if (this.auth.hasRole('expert')) return 'expert';
    // The community track is admin-only since NOTED-15 (not offered to others).
    return null;
  }

  /** Plain label for the track codes the API uses (FR-5.13, FR-5.10). */
  trackLabel(track: string): string {
    return track === 'data' ? 'Official' : track === 'expert' ? 'Expert' : track === 'final' ? 'Final' : 'Community';
  }

  private loadComposition(dsCode: string, query: VulnerabilityQuery, quiet = false): void {
    // `quiet` keeps the panel (and the entry form inside it) on screen while a
    // saved assessment is re-read, instead of blanking it to "Loading".
    if (!quiet) {
      this.loading.set(true);
      this.composition.set(null);
    }
    this.error.set(null);
    this.request?.unsubscribe();
    this.lastChangeRequest?.unsubscribe();
    this.lastChange.set(null);
    this.request = this.api.getVulnerabilityComposition(dsCode, query)
      .pipe(withViewTimeout())
      .subscribe({
      next: (composition) => {
        this.composition.set(composition);
        this.loading.set(false);
        this.loadLastChange(composition);
      },
      error: (err: ApiError) => {
        this.error.set(err.message);
        this.loading.set(false);
      },
    });
  }
}
