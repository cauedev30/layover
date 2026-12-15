/** A dialog covers the page (the phone's full-screen Bastidores): what is behind it must not take the focus. */
export function coveredByDialog(): boolean {
  return document.querySelector('[aria-modal="true"]') !== null;
}
