const prefix = 'mwalimu-';

export async function getJSON<T>(key: string): Promise<T | null> {
  if (typeof localStorage === 'undefined') return null;
  try {
    const raw = localStorage.getItem(prefix + key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export async function setJSON(key: string, value: unknown): Promise<void> {
  localStorage.setItem(prefix + key, JSON.stringify(value));
}

export async function removeKey(key: string): Promise<void> {
  localStorage.removeItem(prefix + key);
}
