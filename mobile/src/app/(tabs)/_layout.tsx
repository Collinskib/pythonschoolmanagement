import { Ionicons } from '@expo/vector-icons';
import { Tabs } from 'expo-router/js-tabs';
import type { ColorValue } from 'react-native';

import { colors } from '@/components/ui';
import { useStore } from '@/lib/store';

type IconName = keyof typeof Ionicons.glyphMap;
function icon(name: IconName) {
  return function TabIcon({ color, size }: { color: ColorValue; size: number }) {
    return <Ionicons name={name} color={color as string} size={size} />;
  };
}

export default function TabsLayout() {
  const { outbox } = useStore();
  return (
    <Tabs screenOptions={{ headerShown: false, tabBarActiveTintColor: colors.primary }}>
      <Tabs.Screen
        name="index"
        options={{ title: 'Home', tabBarIcon: icon('home-outline'), tabBarBadge: outbox.length || undefined }}
      />
      <Tabs.Screen name="students" options={{ title: 'Learners', tabBarIcon: icon('people-outline') }} />
      <Tabs.Screen name="attendance" options={{ title: 'Attendance', tabBarIcon: icon('checkbox-outline') }} />
      <Tabs.Screen name="marks" options={{ title: 'Marks', tabBarIcon: icon('create-outline') }} />
      <Tabs.Screen name="timetable" options={{ title: 'Timetable', tabBarIcon: icon('calendar-outline') }} />
    </Tabs>
  );
}
