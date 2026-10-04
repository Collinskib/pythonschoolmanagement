// Browser builds keep downloaded PDFs in Cache Storage so they open without a connection.
const CACHE = 'mwalimu-reports';
const keyFor = (id: string) => `/mwalimu-reports/${id}.pdf`;

function storage() {
  if (typeof caches === 'undefined') throw new Error('This browser cannot keep reports offline.');
  return caches.open(CACHE);
}

export async function saveReportFile(id: string, data: ArrayBuffer) {
  const cache = await storage();
  await cache.put(keyFor(id), new Response(data, { headers: { 'Content-Type': 'application/pdf' } }));
}

export async function openReportFile(id: string, _title: string) {
  const res = await (await storage()).match(keyFor(id));
  if (!res) throw new Error('This report is no longer saved. Download it again.');
  const url = URL.createObjectURL(await res.blob());
  window.open(url, '_blank');
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export async function deleteReportFile(id: string) {
  await (await storage()).delete(keyFor(id));
}

export async function clearReportFiles() {
  if (typeof caches !== 'undefined') await caches.delete(CACHE);
}
