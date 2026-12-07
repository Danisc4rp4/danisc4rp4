"use client";

import React, { useEffect, useRef } from "react";
import { Provider } from "react-redux";
import { PUBLIC_API_BASE } from "@/lib/api";
import {
  applyGranularPatch,
  makeStore,
  setConnectionState,
  useAppDispatch,
  type AppStore,
} from "@/store/cvStore";
import type { CVPatchEvent, CVPayload } from "@/types/cv";

function LiveStreamSubscriber() {
  const dispatch = useAppDispatch();

  useEffect(() => {
    fetch(`${PUBLIC_API_BASE}/api/portfolio/visit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        path: window.location.pathname || "/",
        referrer: document.referrer || "",
      }),
    }).catch(() => {
      // non-blocking telemetry beacon
    });

    const url = `${PUBLIC_API_BASE}/api/portfolio/events`;
    let es: EventSource | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      es = new EventSource(url);

      es.addEventListener("connected", (evt) => {
        try {
          const parsed = JSON.parse((evt as MessageEvent).data);
          dispatch(
            setConnectionState({
              connected: true,
              sseApiPod: parsed?.pod || null,
            })
          );
        } catch {
          dispatch(setConnectionState({ connected: true }));
        }
      });

      es.addEventListener("cv_patch", (evt) => {
        try {
          const patch = JSON.parse((evt as MessageEvent).data) as CVPatchEvent;
          applyGranularPatch(dispatch, patch);
        } catch (err) {
          console.error("Invalid SSE cv_patch payload:", err);
        }
      });

      es.onerror = () => {
        dispatch(setConnectionState({ connected: false }));
        es?.close();
        if (!disposed) {
          reconnectTimer = setTimeout(connect, 2500);
        }
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      es?.close();
    };
  }, [dispatch]);

  return null;
}

export function StoreProvider({
  initialCV,
  webPod,
  children,
}: {
  initialCV: CVPayload;
  webPod: string | null;
  children: React.ReactNode;
}) {
  const storeRef = useRef<AppStore | null>(null);
  if (!storeRef.current) {
    storeRef.current = makeStore(initialCV, webPod);
  }

  return (
    <Provider store={storeRef.current}>
      <LiveStreamSubscriber />
      {children}
    </Provider>
  );
}
