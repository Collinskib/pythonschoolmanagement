import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { ActivityIndicator, View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { colors } from '@/components/ui';
import { isApproved, StoreProvider, useStore } from '@/lib/store';

function Gate() {
  const { ready, session } = useStore();
  if (!ready) {
    return (
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.bg }}>
        <ActivityIndicator color={colors.primary} size="large" />
      </View>
    );
  }
  const signedIn = !!session?.token;
  const approved = signedIn && isApproved(session?.school);
  return (
    <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colors.bg } }}>
      <Stack.Protected guard={!signedIn}>
        <Stack.Screen name="login" />
        <Stack.Screen name="register" />
      </Stack.Protected>
      <Stack.Protected guard={signedIn && !approved}>
        <Stack.Screen name="pending" />
      </Stack.Protected>
      <Stack.Protected guard={approved}>
        <Stack.Screen name="(tabs)" />
        <Stack.Screen name="student/[id]" options={{ headerShown: true, title: 'Learner' }} />
        <Stack.Screen name="manage/teachers" options={{ headerShown: true, title: 'Teachers' }} />
        <Stack.Screen name="manage/teacher-new" options={{ headerShown: true, title: 'Add teacher' }} />
        <Stack.Screen name="manage/teacher/[id]" options={{ headerShown: true, title: 'Teacher' }} />
        <Stack.Screen name="manage/assessments" options={{ headerShown: true, title: 'Assessments' }} />
        <Stack.Screen name="reports" options={{ headerShown: true, title: 'Report cards' }} />
      </Stack.Protected>
    </Stack>
  );
}

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <StoreProvider>
        <StatusBar style="dark" />
        <Gate />
      </StoreProvider>
    </SafeAreaProvider>
  );
}
