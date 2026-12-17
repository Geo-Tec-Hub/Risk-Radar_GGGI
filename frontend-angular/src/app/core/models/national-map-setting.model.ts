/**
 * Administrator settings for the national map (client NOTED-22/23 items 3, 7).
 * `hidden` withholds a scope's national map for now; `not_assessed` and
 * `not_applicable` label a province that has no profile for the scope.
 * A null subsector covers the whole sector; a null hazard, every hazard.
 */
export type NationalMapSettingKind = 'hidden' | 'not_assessed' | 'not_applicable';

export interface NationalMapSetting {
  readonly id: number;
  readonly setting: NationalMapSettingKind;
  readonly sector: string;
  readonly sectorName: string;
  readonly subsector: string | null;
  readonly subsectorName: string | null;
  readonly hazard: string | null;
  readonly province: string | null;
  readonly provinceName: string | null;
  readonly note: string | null;
}

export interface NationalMapSettingInput {
  readonly setting: NationalMapSettingKind;
  readonly sector: string;
  readonly subsector?: string | null;
  readonly hazard?: string | null;
  readonly province?: string | null;
  readonly note?: string | null;
}

/** True when the WHOLE of this sector (or subsector) is hidden nationally, for
 * every hazard -- the filter bar then leaves it out of the national lists. */
export function hiddenNationally(
  settings: readonly NationalMapSetting[], sector: string, subsector?: string | null,
): boolean {
  return settings.some((s) => s.setting === 'hidden' && s.hazard === null &&
    s.sector === sector && (s.subsector === null || s.subsector === (subsector ?? null)));
}
