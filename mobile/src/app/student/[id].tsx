import { Stack, useLocalSearchParams } from 'expo-router';
import { useMemo, useState } from 'react';
import { Text, View } from 'react-native';

import { Button, Card, Chips, colors, Empty, Field, Heading, Muted, Notice, Screen } from '@/components/ui';
import { ATTENDANCE_LABELS, classLabel, formatMoney, fullName } from '@/lib/data';
import { useStore } from '@/lib/store';
import type { Fee, PaymentOpData } from '@/lib/types';

const METHODS: { value: PaymentOpData['method']; label: string }[] = [
  { value: 'CASH', label: 'Cash' },
  { value: 'MPESA', label: 'M-Pesa' },
  { value: 'BANK', label: 'Bank' },
];

function PaymentForm({ fee, studentName, onDone }: { fee: Fee; studentName: string; onDone: () => void }) {
  const { enqueue } = useStore();
  const [amount, setAmount] = useState('');
  const [method, setMethod] = useState<PaymentOpData['method']>('CASH');
  const [reference, setReference] = useState('');
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    const value = Number(amount);
    if (!Number.isFinite(value) || value <= 0) {
      setError('Enter an amount greater than zero.');
      return;
    }
    if (method !== 'CASH' && !reference.trim()) {
      setError('Enter the M-Pesa / bank reference.');
      return;
    }
    await enqueue(
      { type: 'payment', data: { student_fee_id: fee.id, amount: value, method, reference: reference.trim() } },
      `Payment ${formatMoney(value)} · ${studentName}`,
    );
    onDone();
  };

  return (
    <View style={{ gap: 8 }}>
      <Field label="Amount (KSH)" value={amount} onChangeText={setAmount} keyboardType="decimal-pad" />
      <Chips options={METHODS} value={method} onChange={setMethod} />
      <Field label="Reference (receipt / M-Pesa code)" value={reference} onChangeText={setReference} autoCapitalize="characters" />
      {error && <Notice tone="error">{error}</Notice>}
      <Button title="Record payment" onPress={submit} icon="cash-outline" />
    </View>
  );
}

export default function StudentDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { snapshot } = useStore();
  const [payingFee, setPayingFee] = useState<number | null>(null);
  const [saved, setSaved] = useState(false);
  const student = snapshot?.students.find((s) => String(s.id) === id);

  const marksByAssessment = useMemo(() => {
    if (!snapshot || !student) return [];
    const subjects = new Map(snapshot.subjects.map((s) => [s.id, s.name]));
    return snapshot.assessments
      .map((a) => ({
        assessment: a,
        rows: snapshot.marks
          .filter((m) => m[0] === student.id && m[1] === a.id)
          .map(([, , subj, score, max]) => ({ subject: subjects.get(subj) ?? 'Subject', score, max })),
      }))
      .filter((g) => g.rows.length);
  }, [snapshot, student]);

  if (!snapshot || !student) {
    return <Screen banner={false}><Empty>Learner not found on this phone.</Empty></Screen>;
  }
  const name = fullName(student);
  const fees = snapshot.fees.filter((f) => f.student_id === student.id);
  const attendance = snapshot.attendance.filter((a) => a[0] === student.id).sort((a, b) => b[1].localeCompare(a[1]));
  const counts = { P: 0, A: 0, L: 0 };
  for (const a of attendance) counts[a[2]] += 1;

  return (
    <Screen banner={false}>
      <Stack.Screen options={{ title: name }} />
      <View style={{ gap: 2 }}>
        <Heading>{name}</Heading>
        <Muted>
          Adm {student.admission_number} · {classLabel(snapshot, student.grade_id, student.stream_id)}
          {student.gender ? ` · ${student.gender}` : ''}
        </Muted>
      </View>

      {fees.length > 0 && (
        <Card>
          <Heading>Fees</Heading>
          {saved && <Notice tone="success">Payment saved on this phone. It uploads automatically when there is signal.</Notice>}
          {fees.map((f) => {
            const balance = f.due - f.paid;
            return (
              <View key={f.id} style={{ gap: 6, borderTopWidth: 1, borderColor: colors.border, paddingTop: 10 }}>
                <Text style={{ fontWeight: '600', color: colors.text }}>{f.label}</Text>
                <Muted>Due {formatMoney(f.due)} · Paid {formatMoney(f.paid)}</Muted>
                <Text style={{ color: balance > 0 ? colors.danger : '#047857', fontWeight: '600' }}>
                  {balance > 0 ? `Balance ${formatMoney(balance)}` : balance < 0 ? `Overpaid ${formatMoney(-balance)}` : 'Fully paid'}
                </Text>
                {payingFee === f.id ? (
                  <PaymentForm fee={f} studentName={name} onDone={() => { setPayingFee(null); setSaved(true); }} />
                ) : (
                  <Button title="Record a payment" variant="secondary" onPress={() => { setSaved(false); setPayingFee(f.id); }} />
                )}
              </View>
            );
          })}
        </Card>
      )}

      <Card>
        <Heading>Marks this term</Heading>
        {!marksByAssessment.length && <Muted>No marks yet.</Muted>}
        {marksByAssessment.map(({ assessment, rows }) => (
          <View key={assessment.id} style={{ gap: 4 }}>
            <Text style={{ fontWeight: '600', color: colors.text }}>{assessment.name}</Text>
            {rows.map((r) => (
              <View key={r.subject} style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <Muted>{r.subject}</Muted>
                <Text style={{ color: colors.text }}>{r.score === -1 ? 'Absent' : `${r.score ?? '-'} / ${r.max}`}</Text>
              </View>
            ))}
          </View>
        ))}
      </Card>

      <Card>
        <Heading>Attendance (last 30 days)</Heading>
        <Muted>{counts.P} present · {counts.A} absent · {counts.L} late</Muted>
        {attendance.slice(0, 10).map(([, date, st]) => (
          <View key={date} style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <Muted>{date}</Muted>
            <Text style={{ color: st === 'A' ? colors.danger : colors.text }}>{ATTENDANCE_LABELS[st]}</Text>
          </View>
        ))}
      </Card>
    </Screen>
  );
}
