/** Gravatar URL for an e-mail (SHA-256 of the trimmed, lower-cased address); null when hashing is unavailable. */
export async function gravatarUrl(email: string, size = 80): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle || !email) return null;
  const digest = await subtle.digest('SHA-256', new TextEncoder().encode(email.trim().toLowerCase()));
  const hex = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
  return `https://gravatar.com/avatar/${hex}?s=${size}&d=404`;
}
