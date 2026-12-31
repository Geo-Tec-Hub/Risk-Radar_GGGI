import { HttpClient, HttpParams, HttpResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { environment } from '../../../environments/environment';
import {
  ApprovePayload,
  CurrentUser,
  InterestAreaOption,
  LoginPayload,
  PendingRegistration,
  RegisterPayload,
  RejectPayload,
  ScopeAmendPayload,
  WriteScope,
} from '../models/auth.model';
import { AdminUser, CatalogItem, HazardType, NewVariable, RoleOption } from '../models/catalog.model';
import { ImportBatch, ImportSummary } from '../models/import.model';
import { ProfileScope, ProfileWeights, ProfileWeightsVersion, SaveWeightsPayload, encodeProfileScope } from '../models/profile.model';
import { CoverageSummary, NationalEntryInfo, NationalEntryResult, NationalKey, NationalOverrideChange, VulnerabilityComposition, VulnerabilityQuery, VulnerabilityUnit } from '../models/vulnerability.model';
import { AssessmentForm, AssessmentPayload, AssessmentResult } from '../models/assessment.model';

/** The four import pickers, by display NAME as the import tab holds them. */
export interface ImportScopeNames {
  readonly province: string;
  readonly sector: string;
  readonly subsector?: string;
  readonly hazard: string;
}

/** The session cookie is opaque and HttpOnly (T2b) -- Angular never reads
 * it, but every auth call must still send/receive it, including across the
 * dev proxy's origin. withCredentials is a no-op for same-origin requests
 * and required for a genuinely cross-origin deployment, so it is set on
 * every call here rather than relying on same-origin defaults. */
const WITH_CREDENTIALS = { withCredentials: true };

function toHttpParams(query: Record<string, string | undefined>): HttpParams {
  let params = new HttpParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') {
      params = params.set(key, value);
    }
  }
  return params;
}

/**
 * Typed client for the endpoints in SRS §9 that the public map (Stage 5)
 * needs. Representative, not exhaustive -- extend per-endpoint as later
 * stages need them, matching the path and shape documented in §9.
 *
 * There is no backend yet (PROGRESS_TRACKER.md: Stage 2 -- the first FastAPI
 * code -- has not started), so every call here will fail until it exists.
 * Components must treat that failure as the FR-5.20 error state, not crash.
 */
@Injectable({ providedIn: 'root' })
export class ApiClientService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiBaseUrl;

  /** PUT /national-overrides -- the administrator's national H x E for one
   * division (NOTED-22/23 item 4). Provincial maps are not affected. */
  setNationalOverride(body: {
    sector: string; subsector?: string | null; hazard: string; period: string;
    dsCode: string; value: number; note: string;
  }): Observable<{ ok: boolean; refused: string[] }> {
    return this.http.put<{ ok: boolean; refused: string[] }>(
      `${this.base}/national-overrides`, body, WITH_CREDENTIALS);
  }

  /** DELETE /national-overrides -- back to the calculated national H x E. */
  removeNationalOverride(body: {
    sector: string; subsector?: string | null; hazard: string; period: string; dsCode: string;
  }): Observable<{ ok: boolean; refused: string[] }> {
    return this.http.delete<{ ok: boolean; refused: string[] }>(
      `${this.base}/national-overrides`, { body, withCredentials: true });
  }

  /** GET /national-overrides/last-change -- the change Undo would reverse, or null. */
  getLastNationalChange(key: {
    sector: string; subsector?: string | null; hazard: string; period: string; dsCode: string;
  }): Observable<NationalOverrideChange | null> {
    return this.http.get<NationalOverrideChange | null>(
      `${this.base}/national-overrides/last-change`,
      { params: toHttpParams({ ...key, subsector: key.subsector ?? undefined }), withCredentials: true });
  }

  /** POST /national-overrides/undo -- back to what the division had before that change. */
  undoNationalOverride(body: {
    sector: string; subsector?: string | null; hazard: string; period: string;
    dsCode: string; changeId: number;
  }): Observable<{ ok: boolean; refused: string[] }> {
    return this.http.post<{ ok: boolean; refused: string[] }>(
      `${this.base}/national-overrides/undo`, body, WITH_CREDENTIALS);
  }

  /** GET /national-entries -- experts' national values for one division. */
  getNationalEntries(key: NationalKey): Observable<NationalEntryInfo> {
    return this.http.get<NationalEntryInfo>(`${this.base}/national-entries`,
      { params: toHttpParams({ ...key, subsector: key.subsector ?? undefined }), withCredentials: true });
  }

  /** PUT /national-entries -- my national H x E for one division. */
  saveNationalEntry(body: NationalKey & { value: number; note: string }): Observable<NationalEntryResult> {
    return this.http.put<NationalEntryResult>(`${this.base}/national-entries`, body, WITH_CREDENTIALS);
  }

  /** POST /national-entries/undo -- take back my last change. */
  undoNationalEntry(body: NationalKey & { entryId: number }): Observable<NationalEntryResult> {
    return this.http.post<NationalEntryResult>(`${this.base}/national-entries/undo`, body, WITH_CREDENTIALS);
  }

  /** POST /national-entries/withdraw -- drop my request still waiting for approval. */
  withdrawNationalEntry(body: NationalKey): Observable<NationalEntryResult> {
    return this.http.post<NationalEntryResult>(`${this.base}/national-entries/withdraw`, body, WITH_CREDENTIALS);
  }

  /** GET /vulnerability -- results for the current filter selection. */
  getVulnerability(query: VulnerabilityQuery): Observable<VulnerabilityUnit[]> {
    const params = toHttpParams({ ...query });
    return this.http.get<VulnerabilityUnit[]>(`${this.base}/vulnerability`, { params });
  }

  /** GET /vulnerability/{unit} -- full score composition for one division (FR-5.9). */
  getVulnerabilityComposition(
    dsCode: string,
    query: VulnerabilityQuery,
  ): Observable<VulnerabilityComposition> {
    const params = toHttpParams({ ...query });
    return this.http.get<VulnerabilityComposition>(`${this.base}/vulnerability/${dsCode}`, { params });
  }

  /** GET /assessments/form -- the expert/community entry form for one division. */
  getAssessmentForm(dsCode: string, query: VulnerabilityQuery): Observable<AssessmentForm> {
    const params = toHttpParams({ ...query, ds: dsCode });
    return this.http.get<AssessmentForm>(`${this.base}/assessments/form`, { params, withCredentials: true });
  }

  /** POST /assessments -- save my figures for one division; returns the new score. */
  saveAssessment(payload: AssessmentPayload): Observable<AssessmentResult> {
    return this.http.post<AssessmentResult>(`${this.base}/assessments`, payload, WITH_CREDENTIALS);
  }

  /** POST /assessments/remove -- take one division's assessment (or, admin, the
   * whole sector/hazard dataset when dsCode is null) off the track (NOTED-14). */
  removeAssessment(payload: {
    province: string; sector: string; subsector: string | null; hazard: string;
    period: string; track: string; dsCode: string | null;
  }): Observable<{ removed: number; figuresDeleted: number; indexEntriesDeleted: number; sharedKept: string[] }> {
    return this.http.post<{ removed: number; figuresDeleted: number; indexEntriesDeleted: number; sharedKept: string[] }>(
      `${this.base}/assessments/remove`, payload, WITH_CREDENTIALS);
  }

  /** POST /assessments/undo -- withdraw my waiting change, or go back to the previous version (NOTED-17). */
  undoAssessment(payload: {
    province: string; sector: string; subsector: string | null; hazard: string;
    period: string; track: string; dsCode: string;
  }): Observable<{ action: 'cancelled' | 'restored' | 'pending'; message: string }> {
    return this.http.post<{ action: 'cancelled' | 'restored' | 'pending'; message: string }>(
      `${this.base}/assessments/undo`, payload, WITH_CREDENTIALS);
  }

  /** GET /import/profile -- which profile version an import with these pickers lands in. */
  getImportProfile(scope: ImportScopeNames): Observable<{ profileCode: string; version: number; variables: number }> {
    return this.http.get<{ profileCode: string; version: number; variables: number }>(
      `${this.base}/import/profile`, { params: toHttpParams({ ...scope }), withCredentials: true });
  }

  /** GET /import/template -- the upload workbook for the ACTIVE profile, values pre-filled. */
  downloadImportTemplate(scope: ImportScopeNames): Observable<HttpResponse<Blob>> {
    return this.http.get(`${this.base}/import/template`, {
      params: toHttpParams({ ...scope }), withCredentials: true,
      responseType: 'blob', observe: 'response',
    });
  }

  /** GET /import/climate-template -- the province's climate workbook, columns from its own profiles. */
  downloadClimateTemplate(province: string): Observable<HttpResponse<Blob>> {
    return this.http.get(`${this.base}/import/climate-template`, {
      params: toHttpParams({ province }), withCredentials: true,
      responseType: 'blob', observe: 'response',
    });
  }

  /** GET /maps/pdf -- printable maps (one profile, or every profile of a province). */
  downloadMapsPdf(params: Record<string, string | undefined>): Observable<HttpResponse<Blob>> {
    return this.http.get(`${this.base}/maps/pdf`, {
      params: toHttpParams(params), withCredentials: true,
      responseType: 'blob', observe: 'response',
    });
  }

  /** GET /coverage -- assessed/pending/unassessed counts for the current selection (FR-5.15). */
  getCoverage(query: VulnerabilityQuery): Observable<CoverageSummary> {
    const params = toHttpParams({ ...query });
    return this.http.get<CoverageSummary>(`${this.base}/coverage`, { params });
  }

  /** GET /health -- database, tiles, job queue and AI-layer status. */
  getHealth(): Observable<Record<string, unknown>> {
    return this.http.get<Record<string, unknown>>(`${this.base}/health`);
  }

  /** GET /profiles/{scope}/weights -- current weighting (DATA_ENTRY_WORKFLOW.md Step 2). */
  getProfileWeights(scope: ProfileScope): Observable<ProfileWeights> {
    return this.http.get<ProfileWeights>(
      `${this.base}/profiles/${encodeProfileScope(scope)}/weights`, WITH_CREDENTIALS);
  }

  /** PUT /profiles/{scope}/weights -- saves as a new version; the previous one is kept. */
  /**
   * PUT /profiles/{scope}/weights.
   *
   * The editor works in two blocks; the API takes one flat `items` array with a
   * `domain` on each row, because that is what `save_profile_weights()` needs
   * to enforce the per-domain 100 rule in one pass. The flattening happens here,
   * once, at the boundary — not in the component, and not by making the API
   * carry a shape it does not use.
   */
  saveProfileWeights(scope: ProfileScope, payload: SaveWeightsPayload): Observable<ProfileWeights> {
    const items = [
      ...payload.hazardVariables.map((d) => ({ ...d, domain: 'hazard' as const })),
      ...payload.exposureVariables.map((d) => ({ ...d, domain: 'exposure' as const })),
    ];
    return this.http.put<ProfileWeights>(
      `${this.base}/profiles/${encodeProfileScope(scope)}/weights`,
      { items, panelNote: payload.panelNote },
      WITH_CREDENTIALS,
    );
  }

  /** GET /admin/catalog -- the variable catalogue.
   *
   * `codes` fetches specific variables (the ?add= flow). The filter is applied
   * client-side because the endpoint searches by substring, and a substring
   * search for "PADDY_EXTENT" would also return "PADDY_EXTENT_FINAL" -- close
   * enough to be picked up by mistake, which is exactly the confusion a code is
   * supposed to prevent.
   */
  getCatalog(params: { q?: string; domain?: string; status?: string } = {}): Observable<CatalogItem[]> {
    let qs = new HttpParams();
    if (params.q) qs = qs.set('q', params.q);
    if (params.domain) qs = qs.set('domain', params.domain);
    if (params.status) qs = qs.set('status', params.status);
    return this.http.get<CatalogItem[]>(`${this.base}/admin/catalog`, {
      ...WITH_CREDENTIALS,
      params: qs,
    });
  }

  getCatalogItems(codes: string[]): Observable<CatalogItem[]> {
    const wanted = new Set(codes);
    return this.getCatalog({ status: 'active' }).pipe(
      map((items) => items.filter((i) => wanted.has(i.code))),
    );
  }

  proposeVariable(body: NewVariable): Observable<CatalogItem> {
    return this.http.post<CatalogItem>(`${this.base}/admin/catalog`, body, WITH_CREDENTIALS);
  }

  setVariableStatus(id: number, status: string): Observable<CatalogItem> {
    return this.http.post<CatalogItem>(
      `${this.base}/admin/catalog/${id}/status`, { status }, WITH_CREDENTIALS);
  }

  /** PUT /admin/catalog/{id or code}/unit -- set or clear a variable's unit
   * (admin, expert or data officer; every change is recorded). */
  setVariableUnit(ref: number | string, unit: string | null): Observable<CatalogItem> {
    return this.http.put<CatalogItem>(
      `${this.base}/admin/catalog/${encodeURIComponent(String(ref))}/unit`, { unit }, WITH_CREDENTIALS);
  }

  /** PUT /admin/catalog/{id or code}/source -- a parameter's data source for one
   * province (province code), or the catalogue default (province omitted, admin). */
  setVariableSource(ref: number | string, province: string | null, dataSource: string | null):
      Observable<{ code: string; dataSource: string | null; effectiveDataSource: string | null }> {
    return this.http.put<{ code: string; dataSource: string | null; effectiveDataSource: string | null }>(
      `${this.base}/admin/catalog/${encodeURIComponent(String(ref))}/source`,
      { province, dataSource }, WITH_CREDENTIALS);
  }

  /** PUT /admin/catalog/{id}/direction -- the DEFAULT direction for future use (admin). */
  setVariableDirection(ref: number | string, direction: string): Observable<CatalogItem> {
    return this.http.put<CatalogItem>(
      `${this.base}/admin/catalog/${encodeURIComponent(String(ref))}/direction`, { direction }, WITH_CREDENTIALS);
  }

  /** DELETE /admin/catalog/{id} -- deletes an unused variable, otherwise retires it (admin). */
  deleteVariable(ref: number | string): Observable<{ code: string; outcome: string; message: string }> {
    return this.http.delete<{ code: string; outcome: string; message: string }>(
      `${this.base}/admin/catalog/${encodeURIComponent(String(ref))}`, WITH_CREDENTIALS);
  }

  getHazards(): Observable<HazardType[]> {
    return this.http.get<HazardType[]>(`${this.base}/admin/hazards`, WITH_CREDENTIALS);
  }

  addHazard(body: { code: string; name: string; description?: string }): Observable<HazardType> {
    return this.http.post<HazardType>(`${this.base}/admin/hazards`, body, WITH_CREDENTIALS);
  }

  getUsers(params: { province?: string; sector?: string } = {}): Observable<AdminUser[]> {
    let qs = new HttpParams();
    if (params.province) qs = qs.set('province', params.province);
    if (params.sector) qs = qs.set('sector', params.sector);
    return this.http.get<AdminUser[]>(`${this.base}/admin/users`, {
      ...WITH_CREDENTIALS,
      params: qs,
    });
  }

  getRoles(): Observable<RoleOption[]> {
    return this.http.get<RoleOption[]>(`${this.base}/admin/roles`, WITH_CREDENTIALS);
  }

  setUserRoles(id: number, roles: string[]): Observable<AdminUser> {
    return this.http.put<AdminUser>(`${this.base}/admin/users/${id}/roles`, { roles }, WITH_CREDENTIALS);
  }

  /** GET /profiles/{scope}/weights/history -- version history. */
  getProfileWeightsHistory(scope: ProfileScope): Observable<ProfileWeightsVersion[]> {
    return this.http.get<ProfileWeightsVersion[]>(`${this.base}/profiles/${encodeProfileScope(scope)}/weights/history`);
  }

  /**
   * POST /imports -- upload a workbook for a resolved profile scope.
   * "Nothing loads partially": the caller must treat any error response as
   * the whole file having loaded nothing, not a partial success.
   */
  uploadImport(scope: ProfileScope, file: File): Observable<ImportBatch> {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('scope', encodeProfileScope(scope));
    return this.http.post<ImportBatch>(`${this.base}/imports`, formData);
  }

  /** GET /imports/{id} -- batch status and per-cell errors. */
  getImportBatch(id: string): Observable<ImportBatch> {
    return this.http.get<ImportBatch>(`${this.base}/imports/${id}`);
  }

  /** GET /imports/{id}/summary -- loaded / computed / outstanding (FR-2.12). */
  getImportSummary(id: string): Observable<ImportSummary> {
    return this.http.get<ImportSummary>(`${this.base}/imports/${id}/summary`);
  }

  /** POST /imports/{id}/rollback -- reverses a loaded batch (FR-2.10). */
  rollbackImport(id: string): Observable<ImportBatch> {
    return this.http.post<ImportBatch>(`${this.base}/imports/${id}/rollback`, {});
  }

  // --- T2b: auth & registration ---------------------------------------

  /** GET /reference/interest-areas -- the FULL sector/subsector catalogue.
   * Public, because the registration form has no session yet. Deliberately not
   * /taxonomy, which is scoped to profiles that exist: a sector with no data
   * would be unaskable, and the data cannot exist until someone is granted the
   * sector. */
  getInterestAreaOptions(): Observable<InterestAreaOption[]> {
    return this.http.get<InterestAreaOption[]>(`${this.base}/reference/interest-areas`);
  }

  /** POST /auth/register -- self-registration; the account starts `pending`. */
  register(payload: RegisterPayload): Observable<{ id: number; status: string }> {
    return this.http.post<{ id: number; status: string }>(`${this.base}/auth/register`, payload, WITH_CREDENTIALS);
  }

  /** POST /auth/login -- sets the opaque session cookie on success. */
  login(payload: LoginPayload): Observable<CurrentUser> {
    return this.http.post<CurrentUser>(`${this.base}/auth/login`, payload, WITH_CREDENTIALS);
  }

  /** POST /auth/logout -- revokes the session row server-side, clears the cookie. */
  logout(): Observable<void> {
    return this.http.post<void>(`${this.base}/auth/logout`, {}, WITH_CREDENTIALS);
  }

  /** GET /auth/me -- the server's answer to "who is this session", not a client guess. */
  getMe(): Observable<CurrentUser> {
    return this.http.get<CurrentUser>(`${this.base}/auth/me`, WITH_CREDENTIALS);
  }

  /** GET /admin/registrations -- the approval queue (admin only). */
  getPendingRegistrations(): Observable<PendingRegistration[]> {
    return this.http.get<PendingRegistration[]>(`${this.base}/admin/registrations`, WITH_CREDENTIALS);
  }

  /** POST /admin/registrations/{id}/approve -- grants role + province. */
  approveRegistration(id: number, payload: ApprovePayload): Observable<{ id: number; status: string; role: string }> {
    return this.http.post<{ id: number; status: string; role: string }>(
      `${this.base}/admin/registrations/${id}/approve`, payload, WITH_CREDENTIALS,
    );
  }

  /** GET /admin/users/{id}/scope -- what this account may write, as granted. */
  getUserScope(id: number): Observable<WriteScope> {
    return this.http.get<WriteScope>(`${this.base}/admin/users/${id}/scope`, WITH_CREDENTIALS);
  }

  /** PUT /admin/users/{id}/scope -- REPLACES the scope. An empty list revokes
   * everything, which is a decision the screen must present as such. */
  setUserScope(id: number, payload: ScopeAmendPayload): Observable<WriteScope> {
    return this.http.put<WriteScope>(`${this.base}/admin/users/${id}/scope`, payload, WITH_CREDENTIALS);
  }

  /** POST /admin/registrations/{id}/reject -- also the revocation path for
   * an already-active account (schema_session_addendum.sql's trigger). */
  rejectRegistration(id: number, payload: RejectPayload): Observable<{ id: number; status: string }> {
    return this.http.post<{ id: number; status: string }>(
      `${this.base}/admin/registrations/${id}/reject`, payload, WITH_CREDENTIALS,
    );
  }
}
