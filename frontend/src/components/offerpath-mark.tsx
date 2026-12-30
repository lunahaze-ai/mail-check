/** Shared OfferPath identity; surrounding labels provide the accessible name. */
export function OfferPathMark({size = 24}: {size?: number}) {
  return <span className="offerpath-mark" style={{ width: size, height: size }} aria-hidden="true" />
}

/** Use the same outlined lettering as startup, tinted by the workspace theme. */
export function OfferPathWordmark() {
  return <span className="brand-word" role="img" aria-label="OfferPath">
    <span className="offerpath-lettering" aria-hidden="true" />
  </span>
}
