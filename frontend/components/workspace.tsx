"use client";

import * as React from "react";
import { getScheduleQueue, getSchedulerStatus, type ScheduleItem, type SchedulerStatus } from "@/lib/api";

const Workspace = React.createContext<{
  status: SchedulerStatus | null;
  queue: ScheduleItem[] | null;
  offline: boolean;
}>({ status: null, queue: null, offline: false });

export const useWorkspace = () => React.useContext(Workspace);

export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = React.useState<SchedulerStatus | null>(null);
  const [queue, setQueue] = React.useState<ScheduleItem[] | null>(null);
  const [offline, setOffline] = React.useState(false);
  React.useEffect(() => {
    let live = true;
    let pending = false;
    async function poll() {
      if (pending) return;
      pending = true;
      try {
        const [s, q] = await Promise.all([getSchedulerStatus(), getScheduleQueue()]);
        if (live) {
          setStatus(s);
          setQueue(q);
          setOffline(false);
        }
      } catch {
        if (live) setOffline(true);
      } finally {
        pending = false;
      }
    }
    poll();
    const timer = window.setInterval(poll, 12000);
    return () => { live = false; clearInterval(timer); };
  }, []);
  return <Workspace.Provider value={{ status, queue, offline }}>{children}</Workspace.Provider>;
}
