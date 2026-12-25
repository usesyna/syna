/** A time zone as one reads it: "America/New York". */
export const spoken = (zone: string) => zone.replace(/_/g, ' ')

/** "Europe/Lisbon" is Lisbon. */
export const cityOf = (zone: string) => spoken(zone.slice(zone.lastIndexOf('/') + 1))
