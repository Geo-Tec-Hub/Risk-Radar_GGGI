import { HttpClient } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';

import { environment } from '../../../environments/environment';
import { NationalMapSetting, NationalMapSettingInput } from '../models/national-map-setting.model';

/** National map settings (NOTED-22/23 items 3, 7), loaded once and shared by
 * the filter bar and the admin page. On failure the list stays empty, which
 * only means nothing is hidden on the client -- the API still refuses a
 * withheld map and says why. */
@Injectable({ providedIn: 'root' })
export class NationalMapSettingsService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiBaseUrl}/national-map-settings`;
  private readonly state = signal<readonly NationalMapSetting[]>([]);
  private started = false;

  readonly settings = this.state.asReadonly();

  load(force = false): void {
    if (this.started && !force) return;
    this.started = true;
    this.http.get<NationalMapSetting[]>(this.base).subscribe({
      next: (s) => this.state.set(s),
      error: () => { this.started = false; },
    });
  }

  add(body: NationalMapSettingInput): Observable<NationalMapSetting> {
    return this.http.post<NationalMapSetting>(this.base, body, { withCredentials: true })
      .pipe(tap(() => this.load(true)));
  }

  remove(id: number): Observable<unknown> {
    return this.http.delete(`${this.base}/${id}`, { withCredentials: true })
      .pipe(tap(() => this.load(true)));
  }
}
