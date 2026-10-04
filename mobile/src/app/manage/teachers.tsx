import { router } from 'expo-router';
import { useMemo, useState } from 'react';
import { Pressable, Text, View } from 'react-native';

import { Button, Card, colors, Empty, Field, Muted, Screen, styles } from '@/components/ui';
import { classLabel, teacherName } from '@/lib/data';
import { useStore } from '@/lib/store';

export default function Teachers() {
  const { snapshot, online } = useStore();
  const [query, setQuery] = useState('');
  const admin = snapshot?.admin;

  const teachers = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (admin?.teachers ?? []).filter((t) => `${teacherName(t)} ${t.username}`.toLowerCase().includes(q));
  }, [admin, query]);

  if (!snapshot || !admin) {
    return <Screen><Empty>Only administrators can manage teachers. Connect once to download school data.</Empty></Screen>;
  }

  return (
    <Screen>
      <Button title="Add teacher" icon="person-add-outline" disabled={!online}
        onPress={() => router.push('/manage/teacher-new')} />
      {!online && (
        <Muted>Adding a teacher creates a login, so it needs internet. Subjects and class teachers can still be changed offline.</Muted>
      )}
      <Field label="Search teachers" value={query} onChangeText={setQuery} placeholder="Name or username" />
      <Card style={{ padding: 0, gap: 0, overflow: 'hidden' }}>
        {teachers.map((t) => {
          const subjects = admin.subject_assignments.filter((a) => a.teacher_id === t.id).length;
          return (
            <Pressable key={t.id} accessibilityRole="button" accessibilityLabel={`Open ${teacherName(t)}`}
              onPress={() => router.push({ pathname: '/manage/teacher/[id]', params: { id: String(t.id) } })}
              style={styles.listItem}>
              <View style={{ gap: 2 }}>
                <Text style={{ fontSize: 16, fontWeight: '600', color: colors.text }}>
                  {teacherName(t)}{t.role === 'ADMIN' ? ' · Admin' : ''}
                </Text>
                <Muted>{t.username}</Muted>
                <Muted>
                  {subjects} subject class{subjects === 1 ? '' : 'es'}
                  {t.is_class_teacher ? ` · Class teacher, ${classLabel(snapshot, t.assigned_grade_id, t.assigned_stream_id)}` : ''}
                </Muted>
              </View>
            </Pressable>
          );
        })}
        {!teachers.length && <Empty>No teachers found.</Empty>}
      </Card>
    </Screen>
  );
}
