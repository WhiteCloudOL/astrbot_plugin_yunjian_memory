<script setup lang="ts">
import {
  BookHeart,
  CalendarCheck2,
  FileText,
  FolderOpen,
  Heart,
  IdCard,
  Lightbulb,
  ListChecks,
  MessageCircle,
  Notebook,
  Sparkles,
  UserRound,
  Users,
} from '@lucide/vue'
import type { MemoryKind } from '../types'
defineProps<{ kind: MemoryKind }>()
const inks = {
  preference: [Heart, ''],
  fact: [Lightbulb, 'amber'],
  episode: [Notebook, 'purple'],
  important: [Sparkles, 'amber'],
  profile: [IdCard, 'blue'],
  relation: [Users, 'teal'],
  emotion: [BookHeart, 'red'],
  plan: [CalendarCheck2, 'teal'],
  core: [FolderOpen, ''],
  working: [ListChecks, ''],
  status: [MessageCircle, 'blue'],
  summary: [FileText, 'purple'],
}
</script>
<template>
  <span class="icon-tile" :class="inks[kind]?.[1]" aria-hidden="true"
    ><component :is="inks[kind]?.[0] ?? UserRound"
  /></span>
</template>
