import { Component, computed, effect, inject, input, output, signal } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Observable, Subscription } from 'rxjs';

import { ApiClientService } from '../../core/services/api-client.service';
import { bandFor } from '../../core/models/band.model';
import {
  NationalEntryInfo, NationalEntryResult, NationalKey, VulnerabilityComposition, VulnerabilityQuery,
} from '../../core/models/vulnerability.model';

/**
 * A division on the national Expert map (client, 31 Dec 2026): the index value,
 * how many experts are behind it, who they are, and -- for an expert of that
 * province -- the box to enter their own. H, E and the variables are not shown,
 * because nobody enters them at national level.
 *
 * Form state is in signals: the app runs without zone.js.
 */
@Component({
  selector: 'app-national-entry',
  standalone: true,
  imports: [DatePipe, DecimalPipe, FormsModule],
  templateUrl: './national-entry.component.html',
  styleUrls: ['./division-panel.component.scss', './national-entry.component.scss'],
})
export class NationalEntryComponent {
  private readonly api = inject(ApiClientService);

  readonly dsCode = input.required<string>();
  readonly query = input.required<VulnerabilityQuery>();
  readonly composition = input.required<VulnerabilityComposition>();
  /** The national maps changed: the panel and the map re-read. */
  readonly changed = output<void>();

  readonly info = signal<NationalEntryInfo | null>(null);
  readonly infoError = signal(false);
  readonly value = signal<number | null>(null);
  readonly note = signal('');
  readonly busy = signal(false);
  readonly message = signal<string | null>(null);

  readonly category = computed(() => bandFor(this.composition().value)?.label ?? null);

  readonly canSave = computed(() => {
    const v = this.value();
    return !this.busy() && v !== null && !Number.isNaN(v) && v >= 0 && v <= 1 &&
      this.note().trim().length >= 3;
  });

  private request?: Subscription;
  private shownKey = '';

  constructor() {
    effect(() => {
      const key = this.key();
      // Read again whenever the composition is re-read, too: an administrator's
      // change or a save moves both.
      this.composition();
      const id = JSON.stringify(key);
      if (id !== this.shownKey) {
        this.shownKey = id;
        this.info.set(null);
        this.value.set(null);
        this.note.set('');
        this.message.set(null);
      }
      this.load(key);
    });
  }

  private key(): NationalKey {
    const q = this.query();
    return { sector: q.sector!, subsector: q.subsector ?? null, hazard: q.hazard!,
             period: q.period!, dsCode: this.dsCode() };
  }

  private load(key: NationalKey): void {
    this.request?.unsubscribe();
    this.infoError.set(false);
    this.request = this.api.getNationalEntries(key).subscribe({
      next: (i) => this.info.set(i),
      error: () => { this.info.set(null); this.infoError.set(true); },
    });
  }

  save(): void {
    const value = this.value();
    if (value === null || !this.canSave()) return;
    this.run(this.api.saveNationalEntry({ ...this.key(), value, note: this.note().trim() }));
  }

  undo(entryId: number): void {
    this.run(this.api.undoNationalEntry({ ...this.key(), entryId }));
  }

  withdraw(): void {
    this.run(this.api.withdrawNationalEntry(this.key()));
  }

  private run(call: Observable<NationalEntryResult>): void {
    this.busy.set(true);
    this.message.set(null);
    call.subscribe({
      next: (r) => {
        this.busy.set(false);
        this.message.set(r.refused.length ? r.message + ' Note: ' + r.refused.join('; ') : r.message);
        this.value.set(null);
        this.note.set('');
        this.load(this.key());
        if (!r.pending) this.changed.emit();
      },
      error: (e) => {
        this.busy.set(false);
        const d = e?.error?.detail;
        this.message.set(typeof d === 'string' ? d : 'Not saved.');
        this.load(this.key());
      },
    });
  }
}
