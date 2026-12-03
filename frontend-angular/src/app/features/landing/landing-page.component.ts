import { Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import { AuthService } from '../../core/services/auth.service';

/**
 * '/' is the front door, not a gate: the map is one click away with no
 * account (FR-12.7, §3.1). Authentication controls contribution (entering
 * values, approving, administering), not viewing.
 */
@Component({
  selector: 'app-landing-page',
  standalone: true,
  imports: [RouterLink],
  templateUrl: './landing-page.component.html',
  styleUrl: './landing-page.component.scss',
})
export class LandingPageComponent {
  readonly auth = inject(AuthService);

  /** Decorative mosaic in the hero: a fixed pattern of the four exposure bands
   * (not real data). Deterministic so the page never shimmers between loads. */
  readonly mosaic: readonly number[] = Array.from({ length: 70 }, (_, i) => {
    const x = i % 10;
    const y = Math.floor(i / 10);
    const v = Math.sin(x * 0.9 + 1.3) * Math.cos(y * 1.1 - 0.4) + Math.sin((x + y) * 0.55);
    return v < -0.55 ? 0 : v < 0.1 ? 1 : v < 0.8 ? 2 : 3;
  });

  readonly facts = [
    { n: '340', label: 'DS divisions' },
    { n: '9', label: 'provinces' },
    { n: '8', label: 'sectors' },
    { n: '3', label: 'hazards' },
  ];

  readonly steps = [
    { t: 'Hazard Index (H)', d: 'How often and how severely a hazard — drought, flood or landslide — affects the division.' },
    { t: 'Sector Index (E)', d: 'How much of a sector — such as paddy, tea, livestock, water supply or settlements — is exposed there.' },
    { t: 'Present exposure', d: 'H × E, rescaled from 0 to 1 within the province and shown in four fixed bands, from very low to high.' },
  ];

  readonly tracks = [
    { t: 'Official data', d: 'Figures supplied by the responsible institutions and loaded by the provincial data team.' },
    { t: 'Expert assessment', d: 'Provincial experts refine or replace the figures with their own judgement, with a recorded reason, approved by the provincial administrator.' },
    { t: 'Final map', d: 'What the public sees: the expert assessment where it exists, otherwise the official data. The same rule builds the national maps.' },
  ];

  readonly audiences = [
    { t: 'Planners and the public', d: 'Open the map, pick a province, sector and hazard, and click any division to see exactly how its score was made. Export any map as PDF.', cta: 'View the map', link: '/map' },
    { t: 'Researchers and institutions', d: 'Request the underlying data through the portal. Requests are reviewed and answered by the data-sharing administrator.', cta: 'Request data', link: '/request-data' },
    { t: 'Contributors', d: 'Experts and data officers register, are approved by an administrator, and then enter or upload data from their own province.', cta: 'Register', link: '/register' },
  ];
}
