import { Directory, File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';

const reportsDir = () => new Directory(Paths.document, 'reports');
const fileFor = (id: string) => new File(reportsDir(), `${id}.pdf`);

export async function saveReportFile(id: string, data: ArrayBuffer) {
  reportsDir().create({ intermediates: true, idempotent: true });
  const file = fileFor(id);
  file.create({ overwrite: true });
  file.write(new Uint8Array(data));
}

/** Opens the system sheet so the PDF can be viewed, printed or sent (e.g. WhatsApp) offline. */
export async function openReportFile(id: string, title: string) {
  const file = fileFor(id);
  if (!file.exists) throw new Error('This report is no longer on the phone. Download it again.');
  if (!(await Sharing.isAvailableAsync())) throw new Error('Sharing is not available on this device.');
  await Sharing.shareAsync(file.uri, { mimeType: 'application/pdf', UTI: 'com.adobe.pdf', dialogTitle: title });
}

export async function deleteReportFile(id: string) {
  const file = fileFor(id);
  if (file.exists) file.delete();
}

export async function clearReportFiles() {
  const dir = reportsDir();
  if (dir.exists) dir.delete();
}
