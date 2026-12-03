import { HttpClient } from '@angular/common/http';
import { DatePipe } from '@angular/common';
import { Component, inject, OnInit, signal } from '@angular/core';

import { environment } from '../../../environments/environment';

interface Mine {
  id: number; summary: string; province: string; submittedAt: string; status: string;
  decidedBy: string | null; decidedAt: string | null; decisionNote: string | null; reason: string | null;
}

/**
 * My requests (client NOTED-20, item 2): everything this person sent for
 * approval, what became of it, and the administrator's message -- above all
 * the reason a request was rejected. A waiting request can be withdrawn.
 */
@Component({
  selector: 'app-my-requests',
  standalone: true,
  imports: [DatePipe],
  styleUrl: './admin-shared.scss',
  template: `
  <section class="adm">
    <h2>My requests</h2>
    <p class="adm__hint">Changes you sent for approval, and the administrator's decision. A rejected request shows the
      reason; you will also get a short e-mail whenever a request is approved or rejected.</p>
    @if (error(); as e) { <p class="adm__error" role="alert">{{ e }}</p> }
    @if (items().length === 0) { <p class="adm__muted">You have not sent anything for approval yet.</p> }
    <table class="adm__table">
      <thead><tr><th>Request</th><th>Province</th><th>Sent</th><th>Decision</th><th></th></tr></thead>
      <tbody>
        @for (c of items(); track c.id) {
          <tr>
            <td>{{ c.summary }}
              @if (c.reason) { <div class="adm__reason"><strong>Your reason:</strong> {{ c.reason }}</div> }
            </td>
            <td>{{ c.province }}</td>
            <td>{{ c.submittedAt | date: 'medium' }}</td>
            <td><span [class]="'adm__status adm__status--' + c.status">{{ label(c.status) }}</span>
              @if (c.decisionNote) {
                <div class="adm__reason" style="margin-top:0.3rem">
                  <strong>{{ c.status === 'rejected' ? 'Reason for rejection:' : 'Note:' }}</strong> {{ c.decisionNote }}
                </div>
              }
              @if (c.decidedBy) { <span class="adm__muted">by {{ c.decidedBy }}, {{ c.decidedAt | date: 'medium' }}</span> }
            </td>
            <td>
              @if (c.status === 'pending') {
                <button class="adm__btn adm__btn--ghost" type="button" (click)="withdraw(c)">Withdraw</button>
              }
            </td>
          </tr>
        }
      </tbody>
    </table>
  </section>`,
})
export class MyRequestsComponent implements OnInit {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiBaseUrl;
  readonly items = signal<Mine[]>([]);
  readonly error = signal<string | null>(null);

  ngOnInit(): void { this.load(); }

  label(s: string): string {
    return s === 'pending' ? 'waiting for approval' : s === 'cancelled' ? 'withdrawn' : s;
  }

  load(): void {
    this.http.get<Mine[]>(`${this.base}/approvals/mine`, { withCredentials: true }).subscribe({
      next: (r) => this.items.set(r),
      error: (e) => this.error.set(e?.error?.detail ?? e?.message ?? 'Could not load your requests.'),
    });
  }

  withdraw(c: Mine): void {
    this.http.post(`${this.base}/approvals/${c.id}/cancel`, {}, { withCredentials: true }).subscribe({
      next: () => this.load(),
      error: (e) => this.error.set(e?.error?.detail ?? e?.message ?? 'Not withdrawn.'),
    });
  }
}
