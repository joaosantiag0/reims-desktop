import { useEffect, useState } from "react";
import {
  Activity,
  ArrowLeft,
  Camera,
  FileText,
  Info,
  Play,
  RefreshCw,
  RotateCcw,
  Save,
  Settings,
  Square,
  Terminal,
  Trash2,
} from "lucide-react";
import { Button, Card } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import * as api from "@/services/api";
import type {
  GpuDevice,
  HostDiskInfo,
  HostOverview,
  StatsSample,
  UsbDeviceInfo,
  VmInfo,
  VmSettings,
  VmSnapshot,
  VgpuTestReport,
  VgpuVersion,
} from "@/types/vm";
import { STATUS_META, formatUptime } from "@/utils/format";

function parseEnvText(raw: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const eq = trimmed.indexOf("=");
    if (eq <= 0) continue;
    const k = trimmed.slice(0, eq).trim();
    const v = trimmed.slice(eq + 1).trim();
    if (k) out[k] = v;
  }
  return out;
}

function formatEnvText(env: Record<string, string> | undefined): string {
  if (!env) return "";
  return Object.entries(env)
    .map(([k, v]) => `${k}=${v}`)
    .join("\n");
}

type DetailTab = "overview" | "performance" | "console" | "snapshots" | "settings" | "logs";

export function VmDetailPage({
  vm,
  host,
  gpus,
  statsHistory,
  onBack,
  onStart,
  onStop,
  onOpenConsole,
  onRefresh,
  onToast,
}: {
  vm: VmInfo;
  host: HostOverview | null;
  gpus: GpuDevice[];
  statsHistory: StatsSample[];
  onBack: () => void;
  onStart: (name: string) => void;
  onStop: (name: string, force?: boolean) => void;
  onOpenConsole: (name: string) => void;
  onRefresh: () => void;
  onToast: (kind: "success" | "error" | "info", title: string, desc?: string) => void;
}) {
  const { t, locale } = useI18n();
  const [tab, setTab] = useState<DetailTab>("overview");
  const [logs, setLogs] = useState<string[]>([]);
  const [snapshots, setSnapshots] = useState<VmSnapshot[]>([]);
  const [snapName, setSnapName] = useState("");
  const [snapBusy, setSnapBusy] = useState(false);
  const [settings, setSettings] = useState<VmSettings | null>(null);
  const [envText, setEnvText] = useState("");
  const [forwardsText, setForwardsText] = useState("");
  const [savingSettings, setSavingSettings] = useState(false);
  const [serialLogs, setSerialLogs] = useState(false);
  const [installerPath, setInstallerPath] = useState("");
  const [bootSelection, setBootSelection] = useState(false);
  const [usbDevices, setUsbDevices] = useState<UsbDeviceInfo[]>([]);
  const [hostDisks, setHostDisks] = useState<HostDiskInfo[]>([]);
  const [expandGb, setExpandGb] = useState(50);
  const [maintBusy, setMaintBusy] = useState(false);
  const [vgpuVersion, setVgpuVersion] = useState("");
  const [vgpuVersions, setVgpuVersions] = useState<VgpuVersion[]>([]);
  const [vgpuTestIds, setVgpuTestIds] = useState<string[]>([]);
  const [vgpuBootWait, setVgpuBootWait] = useState(25);
  const [vgpuTestBusy, setVgpuTestBusy] = useState(false);
  const [vgpuTestReport, setVgpuTestReport] = useState<VgpuTestReport | null>(null);
  const activeCapsVersion = vgpuVersion || "system";
  const activeCaps =
    vgpuVersions.find((v) => v.id === activeCapsVersion)?.capabilities || null;
  const canSet = (key: string) =>
    activeCaps ? activeCaps.supports?.[key] !== false : true;
  const canCommand = (name: string) =>
    activeCaps ? activeCaps.commands.includes(name) : true;
  const meta = STATUS_META[vm.status] || STATUS_META.stopped;

  const loadLogs = async (useSerial = serialLogs) => {
    try {
      const lines = await api.getVmLogs(vm.name, 120, useSerial);
      setLogs(lines);
    } catch {
      setLogs([]);
    }
  };

  const loadSettings = async () => {
    try {
      const data = await api.getVmSettings(vm.name);
      setSettings(data);
      setEnvText(formatEnvText(data.extra_env));
      setForwardsText((data.forwards || []).join("\n"));
    } catch (e) {
      onToast("error", t("web.vmdetail.error.loadSettings"), String(e));
    }
    try {
      const [usbs, disks] = await Promise.all([
        api.listVmUsb(vm.name),
        api.listVmDisks(vm.name),
      ]);
      setUsbDevices(usbs);
      setHostDisks(disks);
    } catch {
      // Optional on non-Linux hosts
    }
    try {
      const [versions, current] = await Promise.all([
        api.listVgpuVersions(),
        api.getVmVersion(vm.name),
      ]);
      setVgpuVersions(versions);
      setVgpuVersion(current.version || "");
      setVgpuTestIds(versions.filter((v) => v.id !== "system").map((v) => v.id));
    } catch {
      // Optional on hosts without the version catalog
    }
  };

  const loadSnapshots = async () => {
    try {
      const list = await api.listSnapshots(vm.name);
      setSnapshots(list);
    } catch {
      setSnapshots([]);
    }
  };

  useEffect(() => {
    if (tab === "logs") loadLogs();
    if (tab === "settings") loadSettings();
    if (tab === "snapshots") loadSnapshots();
  }, [tab, vm.name]);

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!settings) return;
    setSavingSettings(true);
    try {
      const payload: VmSettings = {
        ...settings,
        extra_env: parseEnvText(envText),
        forwards: forwardsText
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean),
      };
      const updated = await api.updateVmSettings(vm.name, payload);
      await api.setVmVersion(vm.name, vgpuVersion || null);
      setSettings(updated);
      setEnvText(formatEnvText(updated.extra_env));
      setForwardsText((updated.forwards || []).join("\n"));
      onRefresh();
      onToast(
        "success",
        t("web.vmdetail.toast.settingsSaved"),
        t("web.vmdetail.toast.settingsSavedDesc")
      );
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.settingsSaveError"), String(err));
    } finally {
      setSavingSettings(false);
    }
  };

  const handleInsertInstaller = async () => {
    if (!installerPath.trim()) return;
    setMaintBusy(true);
    try {
      const msg = await api.insertInstaller(vm.name, installerPath.trim());
      setInstallerPath("");
      onToast("success", t("web.vmdetail.toast.installerAttached"), msg);
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.installerAttachError"), String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleEjectInstaller = async () => {
    setMaintBusy(true);
    try {
      const msg = await api.ejectInstaller(vm.name);
      onToast("success", t("web.vmdetail.toast.installerEjected"), msg);
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.installerEjectError"), String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleUpdateOpenCore = async () => {
    setMaintBusy(true);
    try {
      const msg = await api.updateOpenCore(vm.name, bootSelection);
      onToast("success", t("web.vmdetail.toast.opencoreUpdated"), msg);
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.opencoreUpdateError"), String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleReport = async () => {
    setMaintBusy(true);
    try {
      const path = await api.generateVmReport(vm.name);
      onToast("success", t("web.vmdetail.toast.reportGenerated"), path);
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.reportError"), String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleToggleUsb = async (dev: UsbDeviceInfo) => {
    try {
      await api.updateVmUsb(vm.name, dev.attached ? [] : [dev.id], dev.attached ? [dev.id] : []);
      setUsbDevices(await api.listVmUsb(vm.name));
      onToast(
        "success",
        dev.attached ? t("web.vmdetail.toast.usbRemoved") : t("web.vmdetail.toast.usbAttached"),
        dev.name
      );
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.usbError"), String(err));
    }
  };

  const handleToggleDisk = async (disk: HostDiskInfo) => {
    try {
      await api.updateVmDisks(vm.name, disk.attached ? [] : [disk.path], disk.attached ? [disk.path] : []);
      setHostDisks(await api.listVmDisks(vm.name));
      onToast(
        "success",
        disk.attached ? t("web.vmdetail.toast.diskRemoved") : t("web.vmdetail.toast.diskAttached"),
        disk.name
      );
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.diskError"), String(err));
    }
  };

  const handleExpandDisk = async () => {
    if (vm.status === "running") {
      onToast(
        "error",
        t("web.vmdetail.toast.vmRunning"),
        t("web.vmdetail.toast.vmRunningDesc")
      );
      return;
    }
    setMaintBusy(true);
    try {
      const res = await api.resizeVmDisk(vm.name, { add_gb: expandGb });
      onToast(
        "success",
        res.message,
        t("web.vmdetail.toast.diskExpandedDesc")
      );
      onRefresh();
    } catch (err) {
      onToast("error", t("web.vmdetail.toast.diskExpandError"), String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleCreateSnap = async () => {
    if (!snapName.trim()) return;
    setSnapBusy(true);
    try {
      const created = await api.createSnapshot(
        vm.name,
        snapName.trim(),
        t("web.vmdetail.snapshots.createdDescription")
      );
      await loadSnapshots();
      setSnapName("");
      onToast("success", t("web.vmdetail.toast.snapshotCreated", { name: created.name }));
    } catch (e) {
      onToast("error", t("web.vmdetail.toast.snapshotCreateError"), String(e));
    } finally {
      setSnapBusy(false);
    }
  };

  const handleRestoreSnap = async (snapId: string) => {
    setSnapBusy(true);
    try {
      await api.restoreSnapshot(vm.name, snapId);
      onToast("success", t("web.vmdetail.toast.snapshotRestored", { name: snapId }));
    } catch (e) {
      onToast("error", t("web.vmdetail.toast.snapshotRestoreError"), String(e));
    } finally {
      setSnapBusy(false);
    }
  };

  const handleDeleteSnap = async (snapId: string) => {
    setSnapBusy(true);
    try {
      await api.deleteSnapshot(vm.name, snapId);
      await loadSnapshots();
      onToast("success", t("web.vmdetail.toast.snapshotRemoved", { name: snapId }));
    } catch (e) {
      onToast("error", t("web.vmdetail.toast.snapshotRemoveError"), String(e));
    } finally {
      setSnapBusy(false);
    }
  };

  const latest = statsHistory[statsHistory.length - 1];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Button variant="ghost" size="sm" onClick={onBack}>
            <ArrowLeft className="h-4 w-4" />
            {t("web.common.back")}
          </Button>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-xl font-semibold text-white">{vm.name}</h1>
              <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badge}`}>
                <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
                {t(`web.vmdetail.status.${vm.status}`)}
              </span>
            </div>
            <p className="text-xs text-slate-400">{vm.macos_version} • {vm.gpu_name || vm.graphics}</p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {vm.status !== "running" ? (
            <Button variant="primary" size="sm" onClick={() => onStart(vm.name)}>
              <Play className="h-3.5 w-3.5" />
              {t("web.vmdetail.start")}
            </Button>
          ) : (
            <Button variant="danger" size="sm" onClick={() => onStop(vm.name, false)}>
              <Square className="h-3.5 w-3.5" />
              {t("web.vmdetail.stop")}
            </Button>
          )}
          <Button variant="secondary" size="sm" onClick={() => onOpenConsole(vm.name)}>
            <Terminal className="h-3.5 w-3.5 text-blue-400" />
            {t("web.vmdetail.openConsole")}
          </Button>
        </div>
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-[#292A3A] pb-2">
        {[
          { id: "overview", label: t("web.vmdetail.tab.overview"), icon: Info },
          { id: "performance", label: t("web.vmdetail.tab.performance"), icon: Activity },
          { id: "console", label: t("web.vmdetail.tab.console"), icon: Terminal },
          { id: "snapshots", label: t("web.vmdetail.tab.snapshots"), icon: Camera },
          { id: "settings", label: t("web.vmdetail.tab.settings"), icon: Settings },
          { id: "logs", label: t("web.vmdetail.tab.logs"), icon: FileText },
        ].map((tabItem) => {
          const Icon = tabItem.icon;
          const active = tab === tabItem.id;
          return (
            <button
              key={tabItem.id}
              onClick={() => setTab(tabItem.id as DetailTab)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                active
                  ? "bg-violet-600/20 text-violet-200 border border-violet-500/30"
                  : "text-slate-400 hover:bg-white/5 hover:text-white"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {tabItem.label}
            </button>
          );
        })}
      </div>

      {tab === "overview" && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Card className="p-5 space-y-3 text-sm">
            <h3 className="font-semibold text-white">{t("web.vmdetail.overview.title")}</h3>
            <div className="space-y-2 text-xs">
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.overview.name")}</span><span className="text-white">{vm.name}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.overview.system")}</span><span className="text-white">{vm.macos_version}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.overview.ip")}</span><span className="font-mono text-white">{vm.ip_address || t("web.vmdetail.notAvailable")}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.overview.pid")}</span><span className="font-mono text-white">{vm.pid ?? "—"}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.overview.uptime")}</span><span className="text-white">{vm.status === "running" ? formatUptime(vm.uptime_seconds, t("web.common.unavailable")) : "—"}</span></div>
            </div>
          </Card>

          <Card className="p-5 space-y-3 text-sm">
            <h3 className="font-semibold text-white">{t("web.vmdetail.resources.title")}</h3>
            <div className="space-y-2 text-xs">
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.resources.vcpus")}</span><span className="text-white">{vm.cpus}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.resources.ram")}</span><span className="text-white">{vm.memory_gib} GB ({vm.memory_mib} MiB)</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.resources.disk")}</span><span className="text-white">{vm.disk_size_gb ? `${vm.disk_size_gb} GB` : t("web.vmdetail.notAvailable")}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.resources.path")}</span><span className="truncate max-w-[220px] font-mono text-slate-300">{vm.disk_path || "—"}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">{t("web.vmdetail.resources.gpu")}</span><span className="text-white">{vm.gpu_name || vm.graphics}</span></div>
            </div>
          </Card>
        </div>
      )}

      {tab === "performance" && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <Card className="p-5">
            <div className="text-xs text-slate-400">{t("web.vmdetail.performance.hostCpu")}</div>
            <div className="mt-2 text-2xl font-bold text-white">
              {latest ? `${latest.cpu_percent.toFixed(1)}%` : t("web.vmdetail.notAvailable")}
            </div>
          </Card>
          <Card className="p-5">
            <div className="text-xs text-slate-400">{t("web.vmdetail.performance.hostMemory")}</div>
            <div className="mt-2 text-2xl font-bold text-white">
              {latest ? `${latest.ram_percent.toFixed(1)}%` : t("web.vmdetail.notAvailable")}
            </div>
          </Card>
          <Card className="p-5">
            <div className="text-xs text-slate-400">{t("web.vmdetail.performance.gpuDiskNetwork")}</div>
            <div className="mt-2 text-sm text-slate-400">
              {t("web.vmdetail.performance.noGuestAgent")}
            </div>
          </Card>
        </div>
      )}

      {tab === "console" && (
        <Card className="flex flex-col items-center justify-center p-10 text-center">
          <Terminal className="h-10 w-10 text-blue-400" />
          <h3 className="mt-3 text-base font-medium text-white">{t("web.vmdetail.console.title")}</h3>
          <p className="mt-1 max-w-md text-xs text-slate-400">
            {t("web.vmdetail.console.description")}
          </p>
          <Button variant="primary" className="mt-4" onClick={() => onOpenConsole(vm.name)}>
            {t("web.vmdetail.console.openLive")}
          </Button>
        </Card>
      )}

      {tab === "snapshots" && (
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white">{t("web.vmdetail.snapshots.title")}</h3>
              <p className="text-xs text-slate-400">
                {t("web.vmdetail.snapshots.description")}
              </p>
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={snapName}
                onChange={(e) => setSnapName(e.target.value)}
                placeholder={t("web.vmdetail.snapshots.placeholder")}
                className="rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-1.5 text-xs text-white"
              />
              <Button variant="primary" size="sm" loading={snapBusy} disabled={snapBusy || !snapName.trim()} onClick={handleCreateSnap}>
                {t("web.vmdetail.snapshots.create")}
              </Button>
            </div>
          </div>

          {snapshots.length === 0 ? (
            <p className="py-6 text-center text-xs text-slate-500">
              {t("web.vmdetail.snapshots.empty")}
            </p>
          ) : (
            <div className="space-y-2">
              {snapshots.map((s) => (
                <div
                  key={s.id}
                  className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] px-4 py-3 text-xs"
                >
                  <div>
                    <div className="font-medium text-white">{s.name}</div>
                    <div className="text-slate-400">{new Date(s.created_at).toLocaleString(locale)}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button variant="secondary" size="sm" disabled={snapBusy} onClick={() => handleRestoreSnap(s.id)}>
                      <RotateCcw className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="danger" size="sm" disabled={snapBusy} onClick={() => handleDeleteSnap(s.id)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}

      {tab === "settings" && (
        <Card className="p-6">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h3 className="text-base font-semibold text-white">{t("web.vmdetail.settings.title")}</h3>
              <p className="text-xs text-slate-400">
                {t("web.vmdetail.settings.descriptionBefore")} <code className="text-violet-300">reims-ctl set</code>{t("web.vmdetail.settings.descriptionAfter")}
              </p>
            </div>
            {vm.status === "running" && (
              <span className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-xs text-amber-300">
                {t("web.vmdetail.settings.runningWarning")}
              </span>
            )}
          </div>

          {!settings ? (
            <p className="py-6 text-xs text-slate-400">{t("web.vmdetail.settings.loading")}</p>
          ) : (
            <form onSubmit={handleSaveSettings} className="space-y-5 text-xs">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.cpusLabel", { threads: host?.cpu.threads ?? 16 })}
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={host?.cpu.threads ?? 32}
                    value={settings.cpus}
                    onChange={(e) => setSettings({ ...settings, cpus: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.ramLabel", { gb: Math.round(settings.memory_mib / 1024) })}
                  </label>
                  <input
                    type="number"
                    min={2048}
                    step={1024}
                    max={(host?.memory.total_bytes ? Math.floor(host.memory.total_bytes / 1024 ** 3) : 64) * 1024}
                    value={settings.memory_mib}
                    onChange={(e) => setSettings({ ...settings, memory_mib: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.graphicsLabel")}
                  </label>
                  <select
                    value={settings.graphics}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        graphics: e.target.value as "reims-vgpu" | "vmware-svga",
                      })
                    }
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="reims-vgpu">{t("web.vmdetail.settings.graphicsReims")}</option>
                    <option value="vmware-svga">{t("web.vmdetail.settings.graphicsVmware")}</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.gpuLabel")}
                  </label>
                  <select
                    value={settings.gpu_name || ""}
                    disabled={!canSet("set_gpu")}
                    onChange={(e) => setSettings({ ...settings, gpu_name: e.target.value || null })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="">{t("web.vmdetail.settings.gpuAuto")}</option>
                    {gpus.map((g) => (
                      <option key={g.id_string} value={g.name}>
                        {g.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.displaysLabel")}
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={4}
                    value={settings.displays}
                    disabled={!canSet("set_displays")}
                    onChange={(e) => setSettings({ ...settings, displays: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.resolutionLabel")}
                  </label>
                  <input
                    type="text"
                    list="res-presets"
                    value={settings.resolution}
                    disabled={!canSet("set_resolution")}
                    onChange={(e) => setSettings({ ...settings, resolution: e.target.value })}
                    placeholder="1920x1080"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                  <datalist id="res-presets">
                    <option value="1280x720" />
                    <option value="1600x900" />
                    <option value="1920x1080" />
                    <option value="2560x1440" />
                    <option value="2880x1800" />
                    <option value="3840x2160" />
                  </datalist>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.refreshRateLabel")}
                  </label>
                  <input
                    type="text"
                    value={settings.refresh_rate || ""}
                    disabled={!canSet("set_refresh_rate")}
                    onChange={(e) => setSettings({ ...settings, refresh_rate: e.target.value })}
                    placeholder="auto"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.audioLabel")}
                  </label>
                  <select
                    value={settings.audio_backend || "auto"}
                    disabled={!canSet("set_audio_backend")}
                    onChange={(e) => setSettings({ ...settings, audio_backend: e.target.value })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="auto">{t("web.vmdetail.settings.audioAuto")}</option>
                    <option value="pipewire">pipewire</option>
                    <option value="pa">{t("web.vmdetail.settings.audioPa")}</option>
                    <option value="alsa">alsa</option>
                    <option value="none">{t("web.vmdetail.settings.audioNone")}</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.diskControllerLabel")}
                  </label>
                  <select
                    value={settings.disk_controller}
                    disabled={!canSet("set_disk_controller")}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        disk_controller: e.target.value as "ahci" | "nvme" | "virtio",
                      })
                    }
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="ahci">{t("web.vmdetail.settings.diskAhci")}</option>
                    <option value="nvme">NVMe</option>
                    <option value="virtio">{t("web.vmdetail.settings.diskVirtio")}</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.sshPortLabel")}
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={65535}
                    value={settings.ssh_port}
                    disabled={!canSet("set_ssh_port")}
                    onChange={(e) => setSettings({ ...settings, ssh_port: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.macLabel")}
                  </label>
                  <input
                    type="text"
                    value={settings.mac_address}
                    disabled={!canSet("set_mac")}
                    onChange={(e) => setSettings({ ...settings, mac_address: e.target.value })}
                    placeholder="52:54:00:12:34:56"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.stopTimeoutLabel")}
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={3600}
                    value={settings.stop_timeout_secs}
                    disabled={!canSet("set_stop_timeout")}
                    onChange={(e) => setSettings({ ...settings, stop_timeout_secs: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.logLevelLabel")}
                  </label>
                  <input
                    type="text"
                    value={settings.log_level}
                    disabled={!canSet("set_log_level")}
                    onChange={(e) => setSettings({ ...settings, log_level: e.target.value })}
                    placeholder="info"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.extraArgsLabel")}
                  </label>
                  <input
                    type="text"
                    value={settings.extra_args}
                    disabled={!canSet("set_extra_args")}
                    onChange={(e) => setSettings({ ...settings, extra_args: e.target.value })}
                    placeholder="-device ..."
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 font-mono text-xs text-white"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.envLabel")}
                  </label>
                  <textarea
                    rows={3}
                    value={envText}
                    disabled={!canSet("set_env")}
                    onChange={(e) => setEnvText(e.target.value)}
                    placeholder="REIMS_VGPU_WINDOW=0"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 font-mono text-xs text-white"
                  />
                </div>
                <div className="md:col-span-2">
                  <label className="mb-1.5 block font-medium text-slate-300">
                    {t("web.vmdetail.settings.forwardsLabel")}
                  </label>
                  <textarea
                    rows={3}
                    value={forwardsText}
                    disabled={!canSet("set_forward")}
                    onChange={(e) => setForwardsText(e.target.value)}
                    placeholder={"tcp:0.0.0.0:1445-:445\ntcp:127.0.0.1:2222-:22"}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 font-mono text-xs text-white"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">
                    {t("web.vmdetail.settings.forwardsHelp")}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
                {[
                  { key: "audio_enabled", label: t("web.vmdetail.settings.audioEnabled") },
                  { key: "network_enabled", label: t("web.vmdetail.settings.networkEnabled") },
                  { key: "borderless", label: t("web.vmdetail.settings.borderless") },
                  { key: "capture", label: t("web.vmdetail.settings.capture") },
                  { key: "logs_enabled", label: t("web.vmdetail.settings.logsEnabled") },
                ].map((opt) => (
                  <label
                    key={opt.key}
                    className="flex items-center gap-2.5 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2.5 text-slate-200 cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={Boolean(settings[opt.key as keyof VmSettings])}
                      disabled={
                        (opt.key === "audio_enabled" && !canSet("set_audio")) ||
                        (opt.key === "network_enabled" && !canSet("set_network")) ||
                        (opt.key === "borderless" && !canSet("set_borderless")) ||
                        (opt.key === "capture" && !canSet("set_capture")) ||
                        (opt.key === "logs_enabled" && !canSet("set_logs"))
                      }
                      onChange={(e) =>
                        setSettings({ ...settings, [opt.key]: e.target.checked })
                      }
                      className="h-4 w-4 accent-violet-500"
                    />
                    <span>{opt.label}</span>
                  </label>
                ))}
              </div>

              <div className="rounded-xl border border-[#292A3A] bg-[#090A10] p-4 space-y-3">
                <div>
                  <h4 className="text-sm font-semibold text-white">{t("web.vgpu.section")}</h4>
                  <p className="mt-1 text-[11px] text-slate-400">{t("web.vgpu.hint")}</p>
                  {activeCaps && (
                    <p className="mt-1 text-[11px] text-amber-300/80">{t("web.vgpu.capsHint")}</p>
                  )}
                </div>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div>
                    <label className="mb-1.5 block font-medium text-slate-300">{t("web.vgpu.versionLabel")}</label>
                    <select
                      value={vgpuVersion}
                      onChange={(e) => setVgpuVersion(e.target.value)}
                      className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white"
                    >
                      <option value="">{t("web.vgpu.system")}</option>
                      {vgpuVersions.filter((v) => v.id !== "system").map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.label && v.label !== v.id ? `${v.label} (${v.id})` : v.id}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="mb-1.5 block font-medium text-slate-300">{t("web.vgpu.bootWait")}</label>
                    <input
                      type="number"
                      min={0}
                      max={300}
                      value={vgpuBootWait}
                      onChange={(e) => setVgpuBootWait(Number(e.target.value))}
                      className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white"
                    />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <div className="font-medium text-slate-300">{t("web.vgpu.testCandidates")}</div>
                  <div className="flex flex-wrap gap-2">
                    {vgpuVersions.filter((v) => v.id !== "system").map((v) => (
                      <label key={v.id} className="flex items-center gap-2 rounded-lg border border-[#292A3A] px-2.5 py-1.5 text-slate-200">
                        <input
                          type="checkbox"
                          checked={vgpuTestIds.includes(v.id)}
                          onChange={(e) =>
                            setVgpuTestIds(
                              e.target.checked
                                ? [...vgpuTestIds, v.id]
                                : vgpuTestIds.filter((id) => id !== v.id)
                            )
                          }
                          className="h-3.5 w-3.5 accent-violet-500"
                        />
                        <span>{v.id}</span>
                      </label>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    loading={vgpuTestBusy}
                    disabled={vgpuTestBusy || vgpuTestIds.length === 0}
                    onClick={async () => {
                      setVgpuTestBusy(true);
                      setVgpuTestReport(null);
                      try {
                        const report = await api.testVmVersions(vm.name, vgpuTestIds, vgpuBootWait, false);
                        setVgpuTestReport(report);
                        onToast("success", t("web.vgpu.testDone"), report.winner || "");
                      } catch (err) {
                        onToast("error", t("web.vgpu.testFailed"), String(err));
                      } finally {
                        setVgpuTestBusy(false);
                      }
                    }}
                  >
                    {t("web.vgpu.btnTest")}
                  </Button>
                  {vgpuTestReport?.winner && (
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      onClick={async () => {
                        try {
                          await api.setVmVersion(vm.name, vgpuTestReport.winner);
                          setVgpuVersion(vgpuTestReport.winner || "");
                          onToast("success", t("web.vgpu.pinned"), vgpuTestReport.winner || "");
                        } catch (err) {
                          onToast("error", t("web.vgpu.pinFailed"), String(err));
                        }
                      }}
                    >
                      {t("web.vgpu.btnPinBest")}
                    </Button>
                  )}
                </div>
                {vgpuTestReport && (
                  <pre className="max-h-48 overflow-auto rounded-lg border border-[#292A3A] bg-[#090A10] p-2.5 font-mono text-[11px] text-slate-300">
                    {vgpuTestReport.results
                      .map((r) => `${r.version}: ${r.ok ? "OK" : "FAIL"} - ${r.detail}`)
                      .join("\n")}
                  </pre>
                )}
              </div>

              <div className="flex justify-end border-t border-[#292A3A] pt-4">
                <Button type="submit" variant="primary" loading={savingSettings}>
                  <Save className="h-4 w-4" />
                  {t("web.vmdetail.settings.save")}
                </Button>
              </div>

              {/* Maintenance & Passthrough */}
              <div className="space-y-4 border-t border-[#292A3A] pt-5">
                <h4 className="text-sm font-semibold text-white">{t("web.vmdetail.maintenance.title")}</h4>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={installerPath}
                    onChange={(e) => setInstallerPath(e.target.value)}
                    placeholder={t("web.vmdetail.maintenance.installerPlaceholder")}
                    className="flex-1 min-w-[220px] rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
                  />
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy || !installerPath.trim() || !canCommand("insert")} onClick={handleInsertInstaller}>
                    {t("web.vmdetail.maintenance.attachInstaller")}
                  </Button>
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy || !canCommand("eject")} onClick={handleEjectInstaller}>
                    {t("web.vmdetail.maintenance.ejectInstaller")}
                  </Button>
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy || !canCommand("update-opencore")} onClick={handleUpdateOpenCore}>
                    {t("web.vmdetail.maintenance.updateOpenCore")}
                  </Button>
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy || !canCommand("report")} onClick={handleReport}>
                    {t("web.vmdetail.maintenance.generateReport")}
                  </Button>
                  <label className="flex items-center gap-2 text-[11px] text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={bootSelection}
                      onChange={(e) => setBootSelection(e.target.checked)}
                      className="h-4 w-4 accent-violet-500"
                    />
                    {t("vm_settings.boot_selection")}
                  </label>
                </div>

                {usbDevices.length > 0 && (
                  <div className="space-y-2">
                    <div className="font-medium text-slate-300">{t("web.vmdetail.maintenance.usbTitle")}</div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {usbDevices.map((dev) => (
                        <div key={dev.id} className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2">
                          <div>
                            <div className="font-medium text-white">{dev.name}</div>
                            <div className="font-mono text-[11px] text-slate-400">{dev.id} {dev.port ? `(${dev.port})` : ""}</div>
                          </div>
                          <Button type="button" variant={dev.attached ? "danger" : "secondary"} size="sm" onClick={() => handleToggleUsb(dev)}>
                            {dev.attached ? t("web.common.remove") : t("web.vmdetail.attach")}
                          </Button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="rounded-xl border border-[#292A3A] bg-[#090A10] p-3 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-medium text-white">{t("web.vmdetail.diskExpand.title")}</div>
                      <div className="text-[11px] text-slate-400">
                        {t("web.vmdetail.diskExpand.currentSize", {
                          size: vm.disk_size_gb ? `${vm.disk_size_gb} GB` : t("web.vmdetail.diskExpand.auto"),
                        })}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        type="number"
                        min={1}
                        max={4096}
                        value={expandGb}
                        onChange={(e) => setExpandGb(Math.max(1, Number(e.target.value) || 1))}
                        className="w-24 rounded-xl border border-[#292A3A] bg-[#13141E] px-2.5 py-1.5 text-sm text-white"
                      />
                      <span className="text-xs text-slate-400">GB</span>
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        disabled={maintBusy || vm.status === "running"}
                        onClick={handleExpandDisk}
                      >
                        {t("web.vmdetail.diskExpand.button", { gb: expandGb })}
                      </Button>
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {t("web.vmdetail.diskExpand.afterBefore")}{" "}
                    <code className="text-slate-300">sudo diskutil apfs resizeContainer disk0s2 0</code>{t("web.vmdetail.diskExpand.afterAfter")}
                  </div>
                </div>

                {hostDisks.length > 0 && (
                  <div className="space-y-2">
                    <div className="font-medium text-slate-300">{t("web.vmdetail.maintenance.disksTitle")}</div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {hostDisks.map((d) => (
                        <div key={d.path} className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2">
                          <div>
                            <div className="font-medium text-white">{d.name}</div>
                            <div className="font-mono text-[11px] text-slate-400">{d.path}</div>
                          </div>
                          <Button type="button" variant={d.attached ? "danger" : "secondary"} size="sm" onClick={() => handleToggleDisk(d)}>
                            {d.attached ? t("web.common.remove") : t("web.vmdetail.attach")}
                          </Button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </form>
          )}
        </Card>
      )}

      {tab === "logs" && (
        <Card className="p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">
              {serialLogs ? t("web.vmdetail.logs.serialTitle") : t("web.vmdetail.logs.qemuTitle")}
            </h3>
            <div className="flex items-center gap-2">
              <Button
                variant={serialLogs ? "primary" : "secondary"}
                size="sm"
                onClick={() => {
                  const next = !serialLogs;
                  setSerialLogs(next);
                  loadLogs(next);
                }}
              >
                {serialLogs ? t("web.vmdetail.logs.viewQemu") : t("web.vmdetail.logs.viewSerial")}
              </Button>
              <Button variant="secondary" size="sm" onClick={() => loadLogs(serialLogs)}>
                <RefreshCw className="h-3.5 w-3.5" />
                {t("web.common.refresh")}
              </Button>
            </div>
          </div>
          <pre className="max-h-96 overflow-auto rounded-xl border border-[#292A3A] bg-[#090A10] p-3 font-mono text-xs text-slate-300">
            {logs.length > 0 ? logs.join("\n") : t("web.vmdetail.logs.empty")}
          </pre>
        </Card>
      )}
    </div>
  );
}
