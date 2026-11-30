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
  const [tab, setTab] = useState<DetailTab>("overview");
  const [logs, setLogs] = useState<string[]>([]);
  const [snapshots, setSnapshots] = useState<VmSnapshot[]>([]);
  const [snapName, setSnapName] = useState("");
  const [snapBusy, setSnapBusy] = useState(false);
  const [settings, setSettings] = useState<VmSettings | null>(null);
  const [envText, setEnvText] = useState("");
  const [savingSettings, setSavingSettings] = useState(false);
  const [serialLogs, setSerialLogs] = useState(false);
  const [installerPath, setInstallerPath] = useState("");
  const [usbDevices, setUsbDevices] = useState<UsbDeviceInfo[]>([]);
  const [hostDisks, setHostDisks] = useState<HostDiskInfo[]>([]);
  const [expandGb, setExpandGb] = useState(50);
  const [maintBusy, setMaintBusy] = useState(false);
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
    } catch (e) {
      onToast("error", "Não foi possível ler as configurações da VM", String(e));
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
      };
      const updated = await api.updateVmSettings(vm.name, payload);
      setSettings(updated);
      setEnvText(formatEnvText(updated.extra_env));
      onRefresh();
      onToast(
        "success",
        "Configurações salvas",
        "As alterações serão aplicadas na próxima inicialização da VM."
      );
    } catch (err) {
      onToast("error", "Erro ao salvar configurações", String(err));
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
      onToast("success", "Instalador anexado", msg);
    } catch (err) {
      onToast("error", "Erro ao anexar instalador", String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleEjectInstaller = async () => {
    setMaintBusy(true);
    try {
      const msg = await api.ejectInstaller(vm.name);
      onToast("success", "Instalador ejetado", msg);
    } catch (err) {
      onToast("error", "Erro ao ejetar instalador", String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleUpdateOpenCore = async () => {
    setMaintBusy(true);
    try {
      const msg = await api.updateOpenCore(vm.name);
      onToast("success", "OpenCore atualizado", msg);
    } catch (err) {
      onToast("error", "Erro ao atualizar OpenCore", String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleReport = async () => {
    setMaintBusy(true);
    try {
      const path = await api.generateVmReport(vm.name);
      onToast("success", "Relatório gerado", path);
    } catch (err) {
      onToast("error", "Erro ao gerar relatório", String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleToggleUsb = async (dev: UsbDeviceInfo) => {
    try {
      await api.updateVmUsb(vm.name, dev.attached ? [] : [dev.id], dev.attached ? [dev.id] : []);
      setUsbDevices(await api.listVmUsb(vm.name));
      onToast("success", dev.attached ? "USB removido" : "USB anexado", dev.name);
    } catch (err) {
      onToast("error", "Erro no passthrough USB", String(err));
    }
  };

  const handleToggleDisk = async (disk: HostDiskInfo) => {
    try {
      await api.updateVmDisks(vm.name, disk.attached ? [] : [disk.path], disk.attached ? [disk.path] : []);
      setHostDisks(await api.listVmDisks(vm.name));
      onToast("success", disk.attached ? "Disco removido" : "Disco anexado", disk.name);
    } catch (err) {
      onToast("error", "Erro no passthrough de disco", String(err));
    }
  };

  const handleExpandDisk = async () => {
    if (vm.status === "running") {
      onToast("error", "VM em execução", "Desligue a VM antes de expandir o disco virtual.");
      return;
    }
    setMaintBusy(true);
    try {
      const res = await api.resizeVmDisk(vm.name, { add_gb: expandGb });
      onToast(
        "success",
        res.message,
        "Dentro do macOS, execute: sudo diskutil apfs resizeContainer disk0s2 0"
      );
      onRefresh();
    } catch (err) {
      onToast("error", "Erro ao expandir disco", String(err));
    } finally {
      setMaintBusy(false);
    }
  };

  const handleCreateSnap = async () => {
    if (!snapName.trim()) return;
    setSnapBusy(true);
    try {
      const created = await api.createSnapshot(vm.name, snapName.trim(), "Snapshot criado pelo painel web");
      await loadSnapshots();
      setSnapName("");
      onToast("success", `Snapshot "${created.name}" criado`);
    } catch (e) {
      onToast("error", "Erro ao criar snapshot", String(e));
    } finally {
      setSnapBusy(false);
    }
  };

  const handleRestoreSnap = async (snapId: string) => {
    setSnapBusy(true);
    try {
      await api.restoreSnapshot(vm.name, snapId);
      onToast("success", `Snapshot "${snapId}" restaurado`);
    } catch (e) {
      onToast("error", "Erro ao restaurar snapshot", String(e));
    } finally {
      setSnapBusy(false);
    }
  };

  const handleDeleteSnap = async (snapId: string) => {
    setSnapBusy(true);
    try {
      await api.deleteSnapshot(vm.name, snapId);
      await loadSnapshots();
      onToast("success", `Snapshot "${snapId}" removido`);
    } catch (e) {
      onToast("error", "Erro ao remover snapshot", String(e));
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
            Voltar
          </Button>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-xl font-semibold text-white">{vm.name}</h1>
              <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badge}`}>
                <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
                {meta.label}
              </span>
            </div>
            <p className="text-xs text-slate-400">{vm.macos_version} • {vm.gpu_name || vm.graphics}</p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {vm.status !== "running" ? (
            <Button variant="primary" size="sm" onClick={() => onStart(vm.name)}>
              <Play className="h-3.5 w-3.5" />
              Iniciar
            </Button>
          ) : (
            <Button variant="danger" size="sm" onClick={() => onStop(vm.name, false)}>
              <Square className="h-3.5 w-3.5" />
              Parar
            </Button>
          )}
          <Button variant="secondary" size="sm" onClick={() => onOpenConsole(vm.name)}>
            <Terminal className="h-3.5 w-3.5 text-blue-400" />
            Abrir Console
          </Button>
        </div>
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-[#292A3A] pb-2">
        {[
          { id: "overview", label: "Overview", icon: Info },
          { id: "performance", label: "Performance", icon: Activity },
          { id: "console", label: "Console", icon: Terminal },
          { id: "snapshots", label: "Snapshots", icon: Camera },
          { id: "settings", label: "Configurações", icon: Settings },
          { id: "logs", label: "Logs", icon: FileText },
        ].map((tItem) => {
          const Icon = tItem.icon;
          const active = tab === tItem.id;
          return (
            <button
              key={tItem.id}
              onClick={() => setTab(tItem.id as DetailTab)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                active
                  ? "bg-violet-600/20 text-violet-200 border border-violet-500/30"
                  : "text-slate-400 hover:bg-white/5 hover:text-white"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {tItem.label}
            </button>
          );
        })}
      </div>

      {tab === "overview" && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Card className="p-5 space-y-3 text-sm">
            <h3 className="font-semibold text-white">Informações Gerais</h3>
            <div className="space-y-2 text-xs">
              <div className="flex justify-between"><span className="text-slate-400">Nome</span><span className="text-white">{vm.name}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Sistema</span><span className="text-white">{vm.macos_version}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">IP</span><span className="font-mono text-white">{vm.ip_address || "Não disponível"}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">PID QEMU</span><span className="font-mono text-white">{vm.pid ?? "—"}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Uptime</span><span className="text-white">{vm.status === "running" ? formatUptime(vm.uptime_seconds) : "—"}</span></div>
            </div>
          </Card>

          <Card className="p-5 space-y-3 text-sm">
            <h3 className="font-semibold text-white">Recursos Alocados</h3>
            <div className="space-y-2 text-xs">
              <div className="flex justify-between"><span className="text-slate-400">vCPUs</span><span className="text-white">{vm.cpus}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Memória RAM</span><span className="text-white">{vm.memory_gib} GB ({vm.memory_mib} MiB)</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Disco</span><span className="text-white">{vm.disk_size_gb ? `${vm.disk_size_gb} GB` : "Não disponível"}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">Caminho</span><span className="truncate max-w-[220px] font-mono text-slate-300">{vm.disk_path || "—"}</span></div>
              <div className="flex justify-between"><span className="text-slate-400">GPU</span><span className="text-white">{vm.gpu_name || vm.graphics}</span></div>
            </div>
          </Card>
        </div>
      )}

      {tab === "performance" && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <Card className="p-5">
            <div className="text-xs text-slate-400">CPU do Host (tempo real)</div>
            <div className="mt-2 text-2xl font-bold text-white">
              {latest ? `${latest.cpu_percent.toFixed(1)}%` : "Não disponível"}
            </div>
          </Card>
          <Card className="p-5">
            <div className="text-xs text-slate-400">Memória do Host</div>
            <div className="mt-2 text-2xl font-bold text-white">
              {latest ? `${latest.ram_percent.toFixed(1)}%` : "Não disponível"}
            </div>
          </Card>
          <Card className="p-5">
            <div className="text-xs text-slate-400">GPU / Disco / Rede por VM</div>
            <div className="mt-2 text-sm text-slate-400">
              Não disponível (sem guest agent conectado)
            </div>
          </Card>
        </div>
      )}

      {tab === "console" && (
        <Card className="flex flex-col items-center justify-center p-10 text-center">
          <Terminal className="h-10 w-10 text-blue-400" />
          <h3 className="mt-3 text-base font-medium text-white">Console Remoto Integrado</h3>
          <p className="mt-1 max-w-md text-xs text-slate-400">
            Abra o console ao vivo em janela dedicada com suporte a tela cheia, mouse e teclado.
          </p>
          <Button variant="primary" className="mt-4" onClick={() => onOpenConsole(vm.name)}>
            Abrir Console ao Vivo
          </Button>
        </Card>
      )}

      {tab === "snapshots" && (
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white">Snapshots da VM</h3>
              <p className="text-xs text-slate-400">
                Pontos de restauração QCOW2/QMP armazenados no disco da VM.
              </p>
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={snapName}
                onChange={(e) => setSnapName(e.target.value)}
                placeholder="Nome do snapshot..."
                className="rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-1.5 text-xs text-white"
              />
              <Button variant="primary" size="sm" loading={snapBusy} disabled={snapBusy || !snapName.trim()} onClick={handleCreateSnap}>
                Criar Snapshot
              </Button>
            </div>
          </div>

          {snapshots.length === 0 ? (
            <p className="py-6 text-center text-xs text-slate-500">
              Nenhum snapshot criado para esta VM.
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
                    <div className="text-slate-400">{new Date(s.created_at).toLocaleString("pt-BR")}</div>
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
              <h3 className="text-base font-semibold text-white">Configurações da VM</h3>
              <p className="text-xs text-slate-400">
                Alterações são aplicadas via <code className="text-violet-300">reims-ctl set</code> e entram em vigor no próximo boot.
              </p>
            </div>
            {vm.status === "running" && (
              <span className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-xs text-amber-300">
                VM em execução — reinicie após salvar
              </span>
            )}
          </div>

          {!settings ? (
            <p className="py-6 text-xs text-slate-400">Carregando configurações...</p>
          ) : (
            <form onSubmit={handleSaveSettings} className="space-y-5 text-xs">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    vCPUs (máx. {host?.cpu.threads ?? 16})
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
                    Memória RAM (MiB — {Math.round(settings.memory_mib / 1024)} GB)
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
                    Driver Gráfico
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
                    <option value="reims-vgpu">reims-vgpu (Vulkan acelerado)</option>
                    <option value="vmware-svga">vmware-svga (sem aceleração GPU)</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    GPU Física
                  </label>
                  <select
                    value={settings.gpu_name || ""}
                    onChange={(e) => setSettings({ ...settings, gpu_name: e.target.value || null })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="">Automático (melhor GPU Vulkan)</option>
                    {gpus.map((g) => (
                      <option key={g.id_string} value={g.name}>
                        {g.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Monitores (`--displays`, 1–4)
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={4}
                    value={settings.displays}
                    onChange={(e) => setSettings({ ...settings, displays: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Resolução da Janela (WIDTHxHEIGHT)
                  </label>
                  <input
                    type="text"
                    list="res-presets"
                    value={settings.resolution}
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
                    Backend de Áudio (`--audio-backend`)
                  </label>
                  <select
                    value={settings.audio_backend || "auto"}
                    onChange={(e) => setSettings({ ...settings, audio_backend: e.target.value })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="auto">auto (melhor disponível)</option>
                    <option value="pipewire">pipewire</option>
                    <option value="pa">pa (PulseAudio)</option>
                    <option value="alsa">alsa</option>
                    <option value="none">none (mudo no host)</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Controladora de Disco
                  </label>
                  <select
                    value={settings.disk_controller}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        disk_controller: e.target.value as "ahci" | "nvme" | "virtio",
                      })
                    }
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  >
                    <option value="ahci">AHCI (SATA — padrão compatível)</option>
                    <option value="nvme">NVMe</option>
                    <option value="virtio">VirtIO-blk (macOS 26 já instalado)</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Porta SSH (0 = desativada)
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={65535}
                    value={settings.ssh_port}
                    onChange={(e) => setSettings({ ...settings, ssh_port: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Endereço MAC (`--mac`)
                  </label>
                  <input
                    type="text"
                    value={settings.mac_address}
                    onChange={(e) => setSettings({ ...settings, mac_address: e.target.value })}
                    placeholder="52:54:00:12:34:56"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Timeout de Desligamento (segundos, 0 = sem limite)
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={3600}
                    value={settings.stop_timeout_secs}
                    onChange={(e) => setSettings({ ...settings, stop_timeout_secs: Number(e.target.value) })}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Nível de Log (`--log-level` / `REIMS_VGPU_LOG`)
                  </label>
                  <input
                    type="text"
                    value={settings.log_level}
                    onChange={(e) => setSettings({ ...settings, log_level: e.target.value })}
                    placeholder="info"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Argumentos Extras QEMU (`--extra-args`)
                  </label>
                  <input
                    type="text"
                    value={settings.extra_args}
                    onChange={(e) => setSettings({ ...settings, extra_args: e.target.value })}
                    placeholder="-device ..."
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 font-mono text-xs text-white"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block font-medium text-slate-300">
                    Variáveis de Ambiente (`--env KEY=VALUE`, uma por linha)
                  </label>
                  <textarea
                    rows={3}
                    value={envText}
                    onChange={(e) => setEnvText(e.target.value)}
                    placeholder="REIMS_VGPU_WINDOW=0"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 font-mono text-xs text-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
                {[
                  { key: "audio_enabled", label: "Áudio ativo" },
                  { key: "network_enabled", label: "Rede (virtio-net)" },
                  { key: "borderless", label: "Janela sem bordas" },
                  { key: "capture", label: "Capturar mouse/teclado" },
                  { key: "logs_enabled", label: "Logs detalhados vGPU" },
                ].map((opt) => (
                  <label
                    key={opt.key}
                    className="flex items-center gap-2.5 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2.5 text-slate-200 cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={Boolean(settings[opt.key as keyof VmSettings])}
                      onChange={(e) =>
                        setSettings({ ...settings, [opt.key]: e.target.checked })
                      }
                      className="h-4 w-4 accent-violet-500"
                    />
                    <span>{opt.label}</span>
                  </label>
                ))}
              </div>

              <div className="flex justify-end border-t border-[#292A3A] pt-4">
                <Button type="submit" variant="primary" loading={savingSettings}>
                  <Save className="h-4 w-4" />
                  Salvar Configurações
                </Button>
              </div>

              {/* Maintenance & Passthrough */}
              <div className="space-y-4 border-t border-[#292A3A] pt-5">
                <h4 className="text-sm font-semibold text-white">Manutenção & Passthrough (`reims-ctl`)</h4>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={installerPath}
                    onChange={(e) => setInstallerPath(e.target.value)}
                    placeholder="/caminho/para/BaseSystem.dmg"
                    className="flex-1 min-w-[220px] rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
                  />
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy || !installerPath.trim()} onClick={handleInsertInstaller}>
                    Anexar Instalador
                  </Button>
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy} onClick={handleEjectInstaller}>
                    Ejetar Instalador
                  </Button>
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy} onClick={handleUpdateOpenCore}>
                    Atualizar OpenCore
                  </Button>
                  <Button type="button" variant="secondary" size="sm" disabled={maintBusy} onClick={handleReport}>
                    Gerar Relatório (.zip)
                  </Button>
                </div>

                {usbDevices.length > 0 && (
                  <div className="space-y-2">
                    <div className="font-medium text-slate-300">Dispositivos USB do Host (`reims-ctl usb`)</div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {usbDevices.map((dev) => (
                        <div key={dev.id} className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2">
                          <div>
                            <div className="font-medium text-white">{dev.name}</div>
                            <div className="font-mono text-[11px] text-slate-400">{dev.id} {dev.port ? `(${dev.port})` : ""}</div>
                          </div>
                          <Button type="button" variant={dev.attached ? "danger" : "secondary"} size="sm" onClick={() => handleToggleUsb(dev)}>
                            {dev.attached ? "Remover" : "Anexar"}
                          </Button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="rounded-xl border border-[#292A3A] bg-[#090A10] p-3 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-medium text-white">Expandir Disco Virtual (QCOW2)</div>
                      <div className="text-[11px] text-slate-400">
                        Tamanho atual: {vm.disk_size_gb ? `${vm.disk_size_gb} GB` : "Auto"} · Requer VM desligada.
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
                        Expandir (+{expandGb} GB)
                      </Button>
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    Após expandir e ligar o macOS, estenda a partição APFS no Utilitário de Disco ou com{" "}
                    <code className="text-slate-300">sudo diskutil apfs resizeContainer disk0s2 0</code>.
                  </div>
                </div>

                {hostDisks.length > 0 && (
                  <div className="space-y-2">
                    <div className="font-medium text-slate-300">Discos Físicos do Host (`reims-ctl disks`)</div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {hostDisks.map((d) => (
                        <div key={d.path} className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2">
                          <div>
                            <div className="font-medium text-white">{d.name}</div>
                            <div className="font-mono text-[11px] text-slate-400">{d.path}</div>
                          </div>
                          <Button type="button" variant={d.attached ? "danger" : "secondary"} size="sm" onClick={() => handleToggleDisk(d)}>
                            {d.attached ? "Remover" : "Anexar"}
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
              {serialLogs ? "Logs do Console Serial (`serial.log`)" : "Logs do QEMU (`qemu.log`)"}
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
                {serialLogs ? "Ver QEMU Log" : "Ver Serial Log"}
              </Button>
              <Button variant="secondary" size="sm" onClick={() => loadLogs(serialLogs)}>
                <RefreshCw className="h-3.5 w-3.5" />
                Atualizar
              </Button>
            </div>
          </div>
          <pre className="max-h-96 overflow-auto rounded-xl border border-[#292A3A] bg-[#090A10] p-3 font-mono text-xs text-slate-300">
            {logs.length > 0 ? logs.join("\n") : "Nenhum log encontrado para esta VM."}
          </pre>
        </Card>
      )}
    </div>
  );
}
