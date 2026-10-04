import { File, Paths } from 'expo-file-system';

// Cached snapshot/outbox can be several MB for big schools, so keep it in plain files.
function fileFor(key: string) {
  return new File(Paths.document, `mwalimu-${key}.json`);
}

export async function getJSON<T>(key: string): Promise<T | null> {
  const file = fileFor(key);
  if (!file.exists) return null;
  try {
    return JSON.parse(await file.text()) as T;
  } catch {
    return null;
  }
}

export async function setJSON(key: string, value: unknown): Promise<void> {
  const file = fileFor(key);
  if (!file.exists) file.create();
  file.write(JSON.stringify(value));
}

export async function removeKey(key: string): Promise<void> {
  const file = fileFor(key);
  if (file.exists) file.delete();
}
