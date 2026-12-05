import React, { useEffect, useRef, useState } from "react";
import {
  Maximize2,
  Monitor,
  Plug,
  RefreshCw,
  Send,
  Unplug,
  Wifi,
} from "lucide-react";
import { Button, Card } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import * as api from "@/services/api";
import type { ConsoleInfo, VmInfo } from "@/types/vm";
import { computeNormalizedImageCoords } from "@/utils/consoleCoords";

export function RemoteConsolePage({
  vms,
  initialVmName,
  onToast,
}: {
  vms: VmInfo[];
  initialVmName?: string | null;
  onToast: (kind: "success" | "error" | "info", title: string, desc?: string) => void;
}) {
  const { t } = useI18n();
  const [selectedVm, setSelectedVm] = useState<string>(
    initialVmName || vms[0]?.name || ""
  );
  const [quality, setQuality] = useState<"high" | "balanced" | "low">("balanced");
  const [connected, setConnected] = useState(false);
  const [info, setInfo] = useState<ConsoleInfo | null>(null);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [textInput, setTextInput] = useState("");
  const [streamKey, setStreamKey] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const lastMoveRef = useRef<number>(0);
  const inputQueueRef = useRef<Promise<void>>(Promise.resolve());
  const activeButtonRef = useRef<{ button: number; x: number; y: number } | null>(null);

  useEffect(() => {
    const onFsChange = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", onFsChange);
    return () => document.removeEventListener("fullscreenchange", onFsChange);
  }, []);

  useEffect(() => {
    if (initialVmName) setSelectedVm(initialVmName);
  }, [initialVmName]);

  const connect = async (vmName = selectedVm) => {
    if (!vmName) return;
    const t0 = performance.now();
    try {
      const res = await api.getConsoleInfo(vmName);
      setLatencyMs(Math.round(performance.now() - t0));
      setInfo(res);
      if (!res.available) {
        setConnected(false);
        onToast("error", t("web.remote.unavailable_title"), res.reason || t("web.remote.unavailable_reason"));
        return;
      }
      setConnected(true);
      setStreamKey((k) => k + 1);
      window.setTimeout(() => imgRef.current?.focus(), 100);
    } catch (e) {
      setConnected(false);
      onToast("error", t("web.remote.connect_failed"), String(e));
    }
  };

  const disconnect = () => {
    setConnected(false);
    setInfo(null);
  };

  useEffect(() => {
    if (selectedVm && initialVmName) {
      connect(selectedVm);
    }
  }, [initialVmName]);

  const sendInput = (payload: Record<string, unknown>) => {
    if (!info?.input_url || !connected) return;
    const url = info.input_url;
    inputQueueRef.current = inputQueueRef.current
      .then(() => api.sendConsoleInput(url, payload).then(() => undefined))
      .catch(() => undefined);
  };

  useEffect(() => {
    const releaseActiveButton = () => {
      const active = activeButtonRef.current;
      if (!active) return;
      activeButtonRef.current = null;
      sendInput({ type: "mouseup", x: active.x, y: active.y, button: active.button });
    };
    window.addEventListener("mouseup", releaseActiveButton);
    window.addEventListener("blur", releaseActiveButton);
    return () => {
      window.removeEventListener("mouseup", releaseActiveButton);
      window.removeEventListener("blur", releaseActiveButton);
    };
  }, [info?.input_url, connected]);

  const normCoords = (ev: React.MouseEvent<HTMLImageElement>) => {
    const img = ev.currentTarget;
    const rect = img.getBoundingClientRect();
    const natW = img.naturalWidth || info?.width || 0;
    const natH = img.naturalHeight || info?.height || 0;
    return computeNormalizedImageCoords(ev.clientX, ev.clientY, rect, natW, natH);
  };

  const handleSendText = (e: React.FormEvent) => {
    e.preventDefault();
    if (!textInput) return;
    sendInput({ type: "text", text: textInput });
    setTextInput("");
    imgRef.current?.focus();
  };

  const toggleFullscreen = () => {
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    } else {
      stageRef.current?.requestFullscreen().catch(() => {});
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">{t("web.remote.title")}</h1>
          <p className="text-xs text-slate-400">
            {t("web.remote.subtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedVm}
            onChange={(e) => setSelectedVm(e.target.value)}
            className="rounded-lg border border-[#292A3A] bg-[#141520] px-3 py-1.5 text-xs text-white"
          >
            {vms.length === 0 && <option value="">{t("web.remote.no_vm")}</option>}
            {vms.map((v) => (
              <option key={v.name} value={v.name}>
                {v.name} ({v.status})
              </option>
            ))}
          </select>

          <select
            value={quality}
            onChange={(e) => setQuality(e.target.value as typeof quality)}
            className="rounded-lg border border-[#292A3A] bg-[#141520] px-3 py-1.5 text-xs text-white"
          >
            <option value="high">{t("web.remote.quality_high")}</option>
            <option value="balanced">{t("web.remote.quality_balanced")}</option>
            <option value="low">{t("web.remote.quality_low")}</option>
          </select>

          {!connected ? (
            <Button variant="primary" size="sm" onClick={() => connect()} disabled={!selectedVm}>
              <Plug className="h-3.5 w-3.5" />
              {t("web.remote.connect")}
            </Button>
          ) : (
            <>
              <Button variant="secondary" size="sm" onClick={() => connect()}>
                <RefreshCw className="h-3.5 w-3.5" />
                {t("web.remote.reconnect")}
              </Button>
              <Button variant="danger" size="sm" onClick={disconnect}>
                <Unplug className="h-3.5 w-3.5" />
                {t("web.remote.disconnect")}
              </Button>
            </>
          )}
        </div>
      </div>

      {/* Console toolbar + viewport */}
      <Card className="overflow-hidden p-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-3">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium ${
                connected
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : "border-[#292A3A] bg-[#090A10] text-slate-400"
              }`}
            >
              <Wifi className="h-3 w-3" />
              {connected ? t("web.remote.connected") : t("web.remote.disconnected")}
            </span>
            {info?.width && info?.height && (
              <span className="text-slate-400 font-mono">
                {info.width}×{info.height}
              </span>
            )}
            {latencyMs !== null && (
              <span className="text-slate-400">{t("web.remote.latency", { ms: latencyMs })}</span>
            )}
          </div>

          <div className="flex items-center gap-2">
            <form onSubmit={handleSendText} className="flex items-center gap-1.5">
              <input
                type="text"
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                placeholder={t("web.remote.send_placeholder")}
                disabled={!connected}
                className="w-48 rounded-lg border border-[#292A3A] bg-[#090A10] px-2.5 py-1 text-xs text-white placeholder-slate-500"
              />
              <Button type="submit" variant="secondary" size="sm" disabled={!connected}>
                <Send className="h-3 w-3" />
                {t("web.remote.send")}
              </Button>
            </form>
            <Button variant="secondary" size="sm" onClick={toggleFullscreen} disabled={!connected}>
              <Maximize2 className="h-3.5 w-3.5" />
              {t("web.remote.fullscreen")}
            </Button>
          </div>
        </div>

        <div
          ref={stageRef}
          className="flex min-h-[460px] items-center justify-center rounded-xl border border-[#292A3A] bg-[#05060A] overflow-hidden"
        >
          {connected && info?.stream_url ? (
            <img
              key={streamKey}
              ref={imgRef}
              src={api.buildStreamUrl(info.stream_url)}
              alt={t("web.remote.console_alt", { name: selectedVm })}
              tabIndex={0}
              draggable={false}
              onContextMenu={(e) => e.preventDefault()}
              onMouseDown={(e) => {
                e.preventDefault();
                e.currentTarget.focus();
                const { x, y } = normCoords(e);
                const button = e.button === 2 ? 3 : e.button === 1 ? 2 : 1;
                activeButtonRef.current = { button, x, y };
                sendInput({ type: "mousedown", x, y, button });
              }}
              onMouseUp={(e) => {
                e.preventDefault();
                e.stopPropagation();
                const { x, y } = normCoords(e);
                const button = e.button === 2 ? 3 : e.button === 1 ? 2 : 1;
                activeButtonRef.current = null;
                sendInput({ type: "mouseup", x, y, button });
              }}
              onMouseMove={(e) => {
                const now = performance.now();
                if (now - lastMoveRef.current < 50) return;
                lastMoveRef.current = now;
                const { x, y } = normCoords(e);
                sendInput({ type: "mousemove", x, y });
              }}
              onWheel={(e) => {
                e.preventDefault();
                const { x, y } = normCoords(e);
                sendInput({ type: "wheel", x, y, deltaY: e.deltaY });
              }}
              onKeyDown={(e) => {
                e.preventDefault();
                sendInput({ type: "keydown", key: e.key });
              }}
              onKeyUp={(e) => {
                e.preventDefault();
                sendInput({ type: "keyup", key: e.key });
              }}
              className={
                isFullscreen
                  ? "h-screen w-screen max-h-none object-contain cursor-crosshair outline-none select-none"
                  : "max-h-[75vh] w-full object-contain cursor-crosshair outline-none select-none"
              }
            />
          ) : (
            <div className="p-8 text-center">
              <Monitor className="mx-auto h-12 w-12 text-slate-600" />
              <h3 className="mt-3 text-sm font-medium text-white">
                {t("web.remote.empty_title")}
              </h3>
              <p className="mt-1 max-w-md text-xs text-slate-400">
                {t("web.remote.empty_desc")}
              </p>
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}
