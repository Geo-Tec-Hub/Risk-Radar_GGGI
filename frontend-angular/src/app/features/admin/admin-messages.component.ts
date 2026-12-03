import { HttpClient } from '@angular/common/http';
import { DatePipe } from '@angular/common';
import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { environment } from '../../../environments/environment';
import { AuthService } from '../../core/services/auth.service';

interface Msg {
  id: number; fromName: string; fromEmail: string; province: string | null; subject: string; body: string;
  createdAt: string; reply: string | null; repliedBy: string | null; repliedAt: string | null;
}

/**
 * Messages (client NOTED-20, item 12): a provincial administrator writes to the
 * super administrator (who alone handles the model); the super administrator
 * replies. Each message and reply is also e-mailed.
 */
@Component({
  selector: 'app-admin-messages',
  standalone: true,
  imports: [FormsModule, DatePipe],
  styleUrl: './admin-shared.scss',
  template: `
  <section class="adm">
    <h2>Messages</h2>
    <p class="adm__hint">
      @if (isSuper()) { Messages from the provincial administrators. Your reply is e-mailed to them. }
      @else { Write to the Super Administrator — for example to ask for a change to the model, weights or variables,
        which only the Super Administrator handles. The reply is shown here and e-mailed to you. }
    </p>
    @if (!isSuper()) {
      <form class="adm__form" (ngSubmit)="send()">
        <label style="grid-column:1/-1">Subject <input [(ngModel)]="subject" name="subject" maxlength="200" required /></label>
        <label style="grid-column:1/-1">Message <textarea [(ngModel)]="body" name="body" rows="4" maxlength="4000" required></textarea></label>
        <div><button class="adm__btn" type="submit" [disabled]="busy() || subject.trim().length < 3 || body.trim().length < 3">Send to the Super Administrator</button></div>
      </form>
    }
    @if (error(); as e) { <p class="adm__error" role="alert">{{ e }}</p> }
    @if (items().length === 0) { <p class="adm__muted">No messages yet.</p> }
    @for (m of items(); track m.id) {
      <div class="adm__form" style="display:block">
        <strong>{{ m.subject }}</strong>
        <div class="adm__muted">{{ m.fromName }}{{ m.province ? ' · ' + m.province : '' }} · {{ m.createdAt | date: 'medium' }}</div>
        <p style="white-space:pre-wrap">{{ m.body }}</p>
        @if (m.reply) {
          <div class="adm__reason"><strong>Reply from {{ m.repliedBy }}</strong> <span class="adm__muted">{{ m.repliedAt | date: 'medium' }}</span><br />
            <span style="white-space:pre-wrap">{{ m.reply }}</span></div>
        } @else if (isSuper()) {
          <div class="adm__actions">
            <input style="flex:1;min-width:220px" placeholder="Your reply" [ngModel]="replies()[m.id] ?? ''" (ngModelChange)="setReply(m.id, $event)" [name]="'r' + m.id" />
            <button class="adm__btn" type="button" [disabled]="!(replies()[m.id] ?? '').trim() || busy()" (click)="reply(m)">Send reply</button>
          </div>
        } @else { <span class="adm__muted">Waiting for a reply.</span> }
      </div>
    }
  </section>`,
})
export class AdminMessagesComponent implements OnInit {
  private readonly http = inject(HttpClient);
  private readonly auth = inject(AuthService);
  private readonly base = environment.apiBaseUrl;
  readonly isSuper = computed(() => this.auth.hasRole('admin'));
  readonly items = signal<Msg[]>([]);
  readonly error = signal<string | null>(null);
  readonly busy = signal(false);
  readonly replies = signal<Record<number, string>>({});
  subject = '';
  body = '';

  ngOnInit(): void { this.load(); }
  setReply(id: number, v: string): void { this.replies.update((r) => ({ ...r, [id]: v })); }

  load(): void {
    this.http.get<Msg[]>(`${this.base}/messages`, { withCredentials: true }).subscribe({
      next: (r) => this.items.set(r),
      error: (e) => this.error.set(e?.error?.detail ?? e?.message ?? 'Could not load the messages.'),
    });
  }

  send(): void {
    this.busy.set(true); this.error.set(null);
    this.http.post(`${this.base}/messages`, { subject: this.subject.trim(), body: this.body.trim() }, { withCredentials: true }).subscribe({
      next: () => { this.busy.set(false); this.subject = ''; this.body = ''; this.load(); },
      error: (e) => { this.busy.set(false); this.error.set(e?.error?.detail?.[0]?.msg ?? e?.error?.detail ?? 'Not sent.'); },
    });
  }

  reply(m: Msg): void {
    this.busy.set(true); this.error.set(null);
    this.http.post(`${this.base}/messages/${m.id}/reply`, { reply: (this.replies()[m.id] ?? '').trim() }, { withCredentials: true }).subscribe({
      next: () => { this.busy.set(false); this.load(); },
      error: (e) => { this.busy.set(false); this.error.set(e?.error?.detail ?? 'Not sent.'); },
    });
  }
}
