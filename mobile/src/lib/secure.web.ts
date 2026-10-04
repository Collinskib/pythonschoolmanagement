const TOKEN_KEY = 'mwalimu_token';

export async function getToken() {
  return typeof localStorage === 'undefined' ? null : localStorage.getItem(TOKEN_KEY);
}
export async function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token);
}
export async function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}
