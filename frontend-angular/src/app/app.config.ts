import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { ApplicationConfig, provideBrowserGlobalErrorListeners } from '@angular/core';
import { NavigationError, provideRouter, withNavigationErrorHandler } from '@angular/router';

import { apiErrorInterceptor } from './core/interceptors/api-error.interceptor';
import { routes } from './app.routes';

/**
 * A page opened before a deploy still runs the OLD main bundle, which asks
 * for the OLD lazy page files -- gone after the rebuild. The router then fails
 * to load the page and the link does nothing (client NOTED-24 item 2: "not
 * active" for the super admin). Load the new site once, at the page asked for.
 * The session-storage mark stops a loop if the file is missing for another
 * reason.
 */
export function reloadOnStaleChunk(error: NavigationError): void {
  const msg = String((error.error as Error)?.message ?? error.error ?? '');
  const stale = /dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk|MIME type/i.test(msg);
  if (!stale) return;
  const key = 'rr-stale-reload';
  if (sessionStorage.getItem(key) === error.url) return;
  sessionStorage.setItem(key, error.url);
  window.location.assign(error.url);
}

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(routes, withNavigationErrorHandler(reloadOnStaleChunk)),
    provideHttpClient(withInterceptors([apiErrorInterceptor])),
  ]
};
