"use client";

import { useEffect, useRef, useCallback } from "react";
import { useNotificationStore } from "@/stores/notificationStore";
import { useUIStore } from "@/stores/uiStore";
import { useTaskStore } from "@/stores/taskStore";
import { useGoalStore } from "@/stores/goalStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useAuth } from "@/contexts/AuthContext";
import { registerPushNotifications } from "@/lib/pushNotifications";

function playNotificationSound() {
  try {
    const ctx = new (window.AudioContext || (window as any).webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.frequency.value = 800;
    osc.type = "sine";
    gain.gain.setValueAtTime(0.3, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.3);
    osc.start(ctx.currentTime);
    osc.stop(ctx.currentTime + 0.3);
  } catch {}
}

export function NotificationWatcher({ children }: { children: React.ReactNode }) {
  const { user } = useAuth();
  const organization = useOrganizationStore((s) => s.organization);
  const wsRef = useRef<WebSocket | null>(null);
  const retryRef = useRef(0);
  const timerRef = useRef<any>(null);
  const soundEnabledRef = useRef(true);

  const addNotification = useNotificationStore((s) => s.addNotification);
  const refreshUnreadCount = useNotificationStore((s) => s.refreshUnreadCount);
  const addUiNotification = useUIStore((s) => s.addNotification);
  const fetchNotifications = useNotificationStore((s) => s.fetchNotifications);

  const updateTaskFromWs = useTaskStore((s) => s.updateTaskFromWs);
  const addTaskFromWs = useTaskStore((s) => s.addTaskFromWs);
  const updateGoalFromWs = useGoalStore((s) => s.updateGoalFromWs);
  const addGoalFromWs = useGoalStore((s) => s.addGoalFromWs);

  const connect = useCallback(() => {
    const userId = user?.uid;
    const orgId = organization?.id;
    if (!userId || !orgId) return;

    if (wsRef.current) {
      wsRef.current.onclose = null;
      wsRef.current.close();
      wsRef.current = null;
    }

    const rawUrl = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1").replace(/\/api\/v1\/?$/, "");
    const baseWsUrl = rawUrl.replace(/^http/, "ws");
    const token = typeof window !== "undefined" ? localStorage.getItem("yesboss_id_token") : "";
    const wsUrl = `${baseWsUrl}/ws/${encodeURIComponent(orgId)}?user_id=${encodeURIComponent(userId)}&token=${encodeURIComponent(token || "")}`;

    try {
      const ws = new WebSocket(wsUrl);
      let closed = false;
      let opened = false;

      ws.onopen = () => {
        closed = false;
        opened = true;
        retryRef.current = 0;
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          const data = msg.data;

          switch (msg.type) {
            case "notification":
              if (data) {
                const notif = { ...data, id: data._id || data.id };
                addNotification(notif);
                addUiNotification({ type: "info", title: notif.title, message: notif.message });
                if (soundEnabledRef.current) playNotificationSound();
              }
              break;
            case "task_created":
              if (data) addTaskFromWs(data);
              break;
            case "task_updated":
            case "task_update":
              if (data) updateTaskFromWs(data);
              break;
            case "task_assigned":
              if (data) addTaskFromWs(data);
              break;
            case "goal_created":
              if (data) addGoalFromWs(data);
              break;
            case "goal_updated":
              if (data) updateGoalFromWs(data);
              break;
          }
        } catch {}
      };

      ws.onclose = () => {
        if (closed) return;
        closed = true;
        // Refused before it ever opened = not a member of this company yet (a new person still joining).
        // Try a few times, then stop: the next company or sign-in change connects again.
        if (!opened && retryRef.current >= 3) return;
        const delay = Math.min(1000 * 2 ** retryRef.current, 15000);
        retryRef.current += 1;
        timerRef.current = setTimeout(() => connect(), delay);
      };

      ws.onerror = () => {};

      wsRef.current = ws;
    } catch {}
  }, [user, organization, addNotification, addUiNotification, addTaskFromWs, updateTaskFromWs, addGoalFromWs, updateGoalFromWs]);

  useEffect(() => {
    const orgId = organization?.id;
    if (orgId) {
      fetchNotifications({ limit: 50, organization_id: orgId });
    }
    refreshUnreadCount(orgId);
    connect();
    registerPushNotifications();

    const pollInterval = setInterval(() => {
      refreshUnreadCount(orgId);
      if (organization?.id) {
        fetchNotifications({ limit: 10, organization_id: organization.id });
      }
    }, 30000);

    return () => {
      clearInterval(pollInterval);
      if (timerRef.current) clearTimeout(timerRef.current);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [connect, fetchNotifications, refreshUnreadCount, organization?.id]);

  return <>{children}</>;
}
