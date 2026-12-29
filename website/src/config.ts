// Site-wide switches. Flip repoPublic to true on launch day to turn every GitHub call to action into a link.
export const site = 'https://usesyna.com';

/** The GitHub repository is private until launch. While false, GitHub links render as "Coming 12 January". */
export const repoPublic = false;
export const launchDate = '2027-01-12';

export const githubUrl = 'https://github.com/usesyna/syna';
export const sponsorsUrl = 'https://github.com/sponsors/gabry-ts';
export const licenceUrl = repoPublic ? `${githubUrl}/blob/main/LICENSE` : 'https://www.gnu.org/licenses/agpl-3.0.html';

/** Cloudflare Web Analytics token. Empty: no beacon is loaded. Set PUBLIC_CF_BEACON_TOKEN at build time. */
export const beaconToken: string = (import.meta.env.PUBLIC_CF_BEACON_TOKEN ?? '').trim();

/** Visit counts and recordings of some visits, on our own Umami. Only pages served from the site's address are counted. */
export const stats = { src: 'https://stats.claudetorino.dev/script.js', recorder: 'https://stats.claudetorino.dev/recorder.js', id: '34d1f702-453f-4041-b846-66ba51607f12' };

export const privacyEmail = 'privacy@usesyna.com';
export const contactEmail = 'hello@usesyna.com';
