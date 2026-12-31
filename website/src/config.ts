// Site-wide switches. On launch day set released to true, and sponsorsOpen once the GitHub Sponsors profile is live.
export const site = 'https://usesyna.com';

/** Whether the first release is out. While false, the installation says that it arrives on 12 January. */
export const released = true;
/** Whether the GitHub Sponsors profile is live. While false, its links render as "Coming 12 January". */
export const sponsorsOpen = false;
export const launchDate = '2027-01-12';

export const githubUrl = 'https://github.com/usesyna/syna';
export const sponsorsUrl = 'https://github.com/sponsors/gabry-ts';
export const licenceUrl = `${githubUrl}/blob/main/LICENSE`;

/** Cloudflare Web Analytics token. Empty: no beacon is loaded. Set PUBLIC_CF_BEACON_TOKEN at build time. */
export const beaconToken: string = (import.meta.env.PUBLIC_CF_BEACON_TOKEN ?? '').trim();

/** Visit counts, and recordings of the visits whose person said yes, on our own Umami. Only pages served from the site's address are counted. */
export const stats = { src: 'https://stats.claudetorino.dev/script.js', recorder: 'https://stats.claudetorino.dev/recorder.js', id: '34d1f702-453f-4041-b846-66ba51607f12' };

export const privacyEmail = 'privacy@usesyna.com';
export const contactEmail = 'hello@usesyna.com';
