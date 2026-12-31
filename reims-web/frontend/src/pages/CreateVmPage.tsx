import { useEffect, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Cpu, Globe, Laptop, Monitor, ShieldCheck } from "lucide-react";
import { Button, Card } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import * as api from "@/services/api";
import type { CreationTask, CreateVmPayload, GpuDevice, HostOverview, VgpuCapabilities, VgpuVersion } from "@/types/vm";
import { formatBytes } from "@/utils/format";
import { defaultNameForRelease, goldenGateIpswMissing, isGoldenGateRelease } from "@/utils/goldenGate";

interface CreateVmPageProps {
  host: HostOverview | null;
  gpus: GpuDevice[];
  onCreated: () => void;
  onCancel: () => void;
  onToast: (kind: "success" | "error" | "info", title: string, desc?: string) => void;
}

const STEPS = [
  { id: 1, titleKey: "web.create.stepIdentify", icon: Laptop },
  { id: 2, titleKey: "web.create.stepResources", icon: Cpu },
  { id: 3, titleKey: "web.create.stepNetwork", icon: Globe },
  { id: 4, titleKey: "web.create.stepRemoteAccess", icon: Monitor },
  { id: 5, titleKey: "web.create.stepReview", icon: ShieldCheck },
];

export function CreateVmPage({
  host,
  gpus,
  onCreated,
  onCancel,
  onToast,
}: CreateVmPageProps) {
  const { t } = useI18n();
  const [step, setStep] = useState(1);
  const [submitting, setSubmitting] = useState(false);
  const [task, setTask] = useState<CreationTask | null>(null);

  const [form, setForm] = useState<CreateVmPayload>({
    name: "macOS-Tahoe",
    description: "",
    macos_release: "tahoe",
    cpus: 4,
    memory_mib: 8192,
    disk_size_gb: 64,
    storage_type: "qcow2",
    gpu_name: null,
    offline_installer: false,
    custom_installer_path: "",
    existing_disk_path: "",
    disk_mode: "copy",
    graphics: "reims-vgpu",
    displays: 1,
    resolution: "1920x1080",
    refresh_rate: "",
    borderless: false,
    audio_enabled: true,
    network_enabled: true,
    ssh_port: 0,
    mac_address: "",
    forwards: [],
    prev_lang: "",
    logs_enabled: false,
    vgpu_version: "",
    remote_access: true,
    remote_protocol: "mjpeg-xdotool",
  });
  const [forwardsText, setForwardsText] = useState("");
  const [vgpuVersions, setVgpuVersions] = useState<VgpuVersion[]>([]);
  const [systemCaps, setSystemCaps] = useState<VgpuCapabilities | null>(null);
  const [vgpuDefault, setVgpuDefault] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.listVgpuVersions(), api.getVgpuDefault()])
      .then(([versions, def]) => {
        if (cancelled) return;
        setSystemCaps(versions.find((v) => v.id === "system")?.capabilities || null);
        setVgpuVersions(versions.filter((v) => v.id !== "system"));
        setVgpuDefault(def.version || null);
      })
      .catch(() => {
        // Version catalog is optional on hosts without extra stacks.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const maxCpus = host?.cpu.threads ?? 16;
  const hostRamTotalGb = host?.memory.total_bytes
    ? Math.floor(host.memory.total_bytes / 1024 ** 3)
    : 16;
  const reservedRamGb = host?.memory.vm_reserved_bytes
    ? Math.round(host.memory.vm_reserved_bytes / 1024 ** 3)
    : 0;
  const availableRamGb = Math.max(2, hostRamTotalGb - reservedRamGb);
  const availableDiskGb = host?.storage.available_bytes
    ? Math.floor(host.storage.available_bytes / 1024 ** 3)
    : 256;

  const requestedRamGb = Math.round(form.memory_mib / 1024);
  const ramExceeds = requestedRamGb > hostRamTotalGb;
  const diskExceeds = form.disk_size_gb > availableDiskGb;
  const cpuExceeds = form.cpus > maxCpus;
  const nameValid = /^[A-Za-z0-9._-]+$/.test(form.name.trim());
  const isGoldenGate = isGoldenGateRelease(form.macos_release);
  const ggIpswMissing = goldenGateIpswMissing(form.macos_release, form.ipsw);
  const selectedVersionId = form.vgpu_version || (isGoldenGate ? vgpuDefault || "system" : "system");
  const activeCaps =
    selectedVersionId === "system"
      ? systemCaps
      : vgpuVersions.find((v) => v.id === selectedVersionId)?.capabilities || null;
  const canCreate = (key: string) =>
    activeCaps ? activeCaps.supports?.[key] !== false : true;

  useEffect(() => {
    if (!task || task.done) return;
    const timer = window.setInterval(async () => {
      try {
        const updated = await api.getCreationTask(task.task_id);
        setTask(updated);
        if (updated.done) {
          window.clearInterval(timer);
          if (updated.ok) {
            onToast("success", t("web.create.created", { name: updated.vm_name }));
            onCreated();
          } else {
            onToast("error", t("web.create.createFailed"), updated.message);
          }
        }
      } catch (e) {
        window.clearInterval(timer);
        onToast("error", t("web.create.trackError"), String(e));
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [task, onCreated, onToast, t]);

  const handleSubmit = async () => {
    if (!nameValid || cpuExceeds || ramExceeds || diskExceeds || ggIpswMissing) return;
    setSubmitting(true);
    try {
      const forwards = forwardsText
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
      const res = await api.createVm({ ...form, forwards });
      setTask({
        task_id: res.task_id,
        progress: 5,
        message: t("web.create.startingCreation"),
        log: [],
        done: false,
        ok: false,
        vm_name: form.name,
      });
    } catch (e) {
      onToast("error", t("web.create.startCreationFailed"), String(e));
    } finally {
      setSubmitting(false);
    }
  };

  if (task) {
    return (
      <Card className="mx-auto max-w-2xl p-6 space-y-4">
        <h2 className="text-lg font-semibold text-white">
          {t("web.create.provisioning", { name: task.vm_name })}
        </h2>
        <div className="h-2.5 w-full overflow-hidden rounded-full bg-[#090A10]">
          <div
            className="h-full rounded-full bg-gradient-to-r from-violet-500 via-blue-500 to-fuchsia-500 transition-all"
            style={{ width: `${task.progress}%` }}
          />
        </div>
        <div className="flex justify-between text-xs text-slate-300">
          <span>{task.message || t("web.create.processing")}</span>
          <span>{task.progress}%</span>
        </div>
        <pre className="h-56 overflow-auto rounded-xl border border-[#292A3A] bg-[#090A10] p-3 font-mono text-xs text-slate-300">
          {task.log.join("\n") || t("web.create.awaitingLogs")}
        </pre>
        {task.done && (
          <div className="flex justify-end">
            <Button variant="primary" onClick={onCreated}>
              {t("web.create.goToMyVms")}
            </Button>
          </div>
        )}
      </Card>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-white">{t("web.create.title")}</h1>
        <p className="text-xs text-slate-400">
          {t("web.create.subtitle")}
        </p>
      </div>

      {/* Stepper */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {STEPS.map((s) => {
          const Icon = s.icon;
          const active = step === s.id;
          const done = step > s.id;
          return (
            <button
              key={s.id}
              onClick={() => s.id < step && setStep(s.id)}
              className={`flex items-center gap-2 rounded-xl border px-3 py-2.5 text-left text-xs font-medium transition-all ${
                active
                  ? "border-violet-500/50 bg-violet-500/15 text-white"
                  : done
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                    : "border-[#292A3A] bg-[#141520] text-slate-400"
              }`}
            >
              {done ? <Check className="h-3.5 w-3.5 shrink-0" /> : <Icon className="h-3.5 w-3.5 shrink-0" />}
              <span className="truncate">{s.id}. {t(s.titleKey)}</span>
            </button>
          );
        })}
      </div>

      <Card className="p-6">
        {step === 1 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-white">{t("web.create.s1Heading")}</h2>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.vmNameLabel")}
                </label>
                <input
                  type="text"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white focus:border-violet-500 focus:outline-none"
                />
                {!nameValid && (
                  <p className="mt-1 text-xs text-rose-400">
                    {t("web.create.nameHint")}
                  </p>
                )}
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.macosVersionLabel")}
                </label>
                <select
                  value={form.macos_release}
                  onChange={(e) => {
                    const release = e.target.value;
                    setForm({
                      ...form,
                      macos_release: release,
                      name: defaultNameForRelease(release, form.name),
                    });
                  }}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white focus:border-violet-500 focus:outline-none"
                >
                  <option value="tahoe">macOS 26 Tahoe (Recovery Apple)</option>
                  <option value="sequoia">macOS 15 Sequoia (Recovery Apple)</option>
                  <option value="sonoma">macOS 14 Sonoma (Recovery Apple)</option>
                  <option value="ventura">macOS 13 Ventura (Recovery Apple)</option>
                  <option value="golden-gate">{t("web.create.releaseGoldenGate")}</option>
                </select>
              </div>
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                {t("web.create.descriptionLabel")}
              </label>
              <input
                type="text"
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                placeholder={t("web.create.descriptionPlaceholder")}
                className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
              />
            </div>

            {isGoldenGate && (
              <div className="rounded-xl border border-violet-500/30 bg-violet-500/5 p-3.5">
                <label className="mb-1.5 block text-xs font-medium text-slate-200">
                  {t("web.create.goldenGateIpswLabel")}
                </label>
                <input
                  type="text"
                  value={form.ipsw || ""}
                  onChange={(e) => setForm({ ...form, ipsw: e.target.value })}
                  placeholder={t("web.create.goldenGateIpswPlaceholder")}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                />
                <p className="mt-1.5 text-[11px] text-slate-400">
                  {t("web.create.goldenGateIpswHint")}
                </p>
                {ggIpswMissing && (
                  <p className="mt-1.5 text-xs text-rose-400">
                    {t("web.create.goldenGateIpswRequired")}
                  </p>
                )}
                {vgpuVersions.length > 0 && (
                  <div className="mt-3">
                    <label className="mb-1.5 block text-xs font-medium text-slate-200">
                      {t("web.vgpu.versionLabel")}
                    </label>
                    <select
                      value={form.vgpu_version || ""}
                      onChange={(e) => setForm({ ...form, vgpu_version: e.target.value })}
                      className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                    >
                      <option value="">
                        {t("web.vgpu.defaultOption", {
                          version: vgpuDefault || t("web.vgpu.system"),
                        })}
                      </option>
                      {vgpuVersions.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.label && v.label !== v.id ? `${v.label} (${v.id})` : v.id}
                        </option>
                      ))}
                    </select>
                    <p className="mt-1.5 text-[11px] text-slate-400">{t("web.vgpu.createHint")}</p>
                  </div>
                )}
              </div>
            )}

            {activeCaps && (
              <p className="rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-[11px] text-slate-400">
                {t("web.vgpu.capsHint")}
              </p>
            )}

            {!isGoldenGate && (
              <label className="flex items-center gap-2.5 rounded-xl border border-[#292A3A] bg-[#090A10] px-3.5 py-2.5 text-xs text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(form.offline_installer)}
                  disabled={!canCreate("create_offline")}
                  onChange={(e) => setForm({ ...form, offline_installer: e.target.checked })}
                  className="h-4 w-4 accent-violet-500"
                />
                <span>{t("web.create.offlineInstaller")}</span>
              </label>
            )}

            <details className="rounded-xl border border-[#292A3A] bg-[#090A10] p-3.5">
              <summary className="cursor-pointer text-xs font-semibold text-slate-200 select-none">
                {t("web.create.advancedInstaller")}
              </summary>
              <div className="mt-3 grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-300">
                    {t("web.create.customInstallerLabel")}
                  </label>
                  <input
                    type="text"
                    value={form.custom_installer_path || ""}
                    disabled={!canCreate("create_installer")}
                    onChange={(e) => setForm({ ...form, custom_installer_path: e.target.value })}
                    placeholder={t("web.create.customInstallerPlaceholder")}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white placeholder-slate-500"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-300">
                    {t("web.create.existingDiskLabel")}
                  </label>
                  <div className="flex gap-2">
                    <input
                      type="text"
                      value={form.existing_disk_path || ""}
                      disabled={!canCreate("create_disk")}
                      onChange={(e) => setForm({ ...form, existing_disk_path: e.target.value })}
                      placeholder={t("web.create.existingDiskPlaceholder")}
                      className="flex-1 rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white placeholder-slate-500"
                    />
                    <select
                      value={form.disk_mode || "copy"}
                      disabled={!canCreate("create_disk_mode")}
                      onChange={(e) => setForm({ ...form, disk_mode: e.target.value as "copy" | "in-place" })}
                      className="rounded-xl border border-[#292A3A] bg-[#141520] px-2.5 py-2 text-xs text-white"
                    >
                      <option value="copy">copy</option>
                      <option value="in-place">in-place</option>
                    </select>
                  </div>
                </div>
                {!isGoldenGate && (
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-slate-300">
                      {t("web.create.ipswLabel")}
                    </label>
                    <input
                      type="text"
                      value={form.ipsw || ""}
                      onChange={(e) => setForm({ ...form, ipsw: e.target.value })}
                      placeholder={t("web.create.ipswPlaceholder")}
                      className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white placeholder-slate-500"
                    />
                  </div>
                )}
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-300">
                    {t("web.create.opencoreLabel")}
                  </label>
                  <input
                    type="text"
                    value={form.opencore_path || ""}
                    onChange={(e) => setForm({ ...form, opencore_path: e.target.value })}
                    placeholder={t("web.create.opencorePlaceholder")}
                    className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white placeholder-slate-500"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-300">
                    {t("web.create.prevLangLabel")}
                  </label>
                  <input
                    type="text"
                    value={form.prev_lang || ""}
                    disabled={!canCreate("create_prev_lang")}
                    onChange={(e) => setForm({ ...form, prev_lang: e.target.value })}
                    placeholder="en-US:0"
                    className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white placeholder-slate-500"
                  />
                </div>
              </div>
            </details>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-5">
            <h2 className="text-base font-semibold text-white">{t("web.create.s2Heading")}</h2>

            {/* Host availability summary */}
            <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs sm:grid-cols-3">
              <div>
                <span className="text-slate-400">{t("web.create.threadsAvailable")}</span>
                <div className="mt-0.5 font-semibold text-white">{maxCpus} threads</div>
              </div>
              <div>
                <span className="text-slate-400">{t("web.create.ramAvailable")}</span>
                <div className="mt-0.5 font-semibold text-blue-300">
                  {t("web.create.ramSummary", {
                    available: availableRamGb,
                    total: hostRamTotalGb,
                    reserved: reservedRamGb,
                  })}
                </div>
              </div>
              <div>
                <span className="text-slate-400">{t("web.create.diskAvailable")}</span>
                <div className="mt-0.5 font-semibold text-emerald-300">
                  {formatBytes(host?.storage.available_bytes, 1, t("web.common.unavailable"))}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.vcpusLabel", { max: maxCpus })}
                </label>
                <input
                  type="number"
                  min={1}
                  max={maxCpus}
                  value={form.cpus}
                  onChange={(e) => setForm({ ...form, cpus: Number(e.target.value) })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                />
                {cpuExceeds && <p className="mt-1 text-xs text-rose-400">{t("web.create.cpuExceeds")}</p>}
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.memoryLabel", { gb: requestedRamGb })}
                </label>
                <input
                  type="number"
                  min={4096}
                  step={1024}
                  max={hostRamTotalGb * 1024}
                  value={form.memory_mib}
                  onChange={(e) => setForm({ ...form, memory_mib: Number(e.target.value) })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                />
                {ramExceeds && (
                  <p className="mt-1 text-xs text-rose-400">{t("web.create.ramExceeds")}</p>
                )}
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.diskSizeLabel")}
                </label>
                <input
                  type="number"
                  min={32}
                  max={availableDiskGb}
                  value={form.disk_size_gb}
                  onChange={(e) => setForm({ ...form, disk_size_gb: Number(e.target.value) })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                />
                {diskExceeds && (
                  <p className="mt-1 text-xs text-rose-400">{t("web.create.diskExceeds")}</p>
                )}
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.gpuLabel")}
                </label>
                <select
                  value={form.gpu_name || ""}
                  onChange={(e) => setForm({ ...form, gpu_name: e.target.value || null })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                >
                  <option value="">{t("web.create.gpuAuto")}</option>
                  {gpus.map((g) => (
                    <option key={g.id_string} value={g.name}>
                      {g.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.graphicsLabel")}
                </label>
                <select
                  value={form.graphics || "reims-vgpu"}
                  onChange={(e) => setForm({ ...form, graphics: e.target.value as "reims-vgpu" | "vmware-svga" })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                >
                  <option value="reims-vgpu">{t("web.create.graphicsReims")}</option>
                  <option value="vmware-svga">{t("web.create.graphicsVmware")}</option>
                </select>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.displaysLabel")}
                </label>
                <div className="flex gap-2">
                  <input
                    type="number"
                    min={1}
                    max={4}
                    value={form.displays ?? 1}
                    onChange={(e) => setForm({ ...form, displays: Number(e.target.value) })}
                    className="w-20 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                  <input
                    type="text"
                    value={form.resolution || "1920x1080"}
                    onChange={(e) => setForm({ ...form, resolution: e.target.value })}
                    placeholder="1920x1080"
                    className="flex-1 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.refreshRateLabel")}
                </label>
                <input
                  type="text"
                  value={form.refresh_rate || ""}
                  disabled={!canCreate("create_refresh_rate")}
                  onChange={(e) => setForm({ ...form, refresh_rate: e.target.value })}
                  placeholder="auto"
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
              <label className="flex items-center gap-2 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(form.borderless)}
                  disabled={!canCreate("create_borderless")}
                  onChange={(e) => setForm({ ...form, borderless: e.target.checked })}
                  className="h-4 w-4 accent-violet-500"
                />
                <span>{t("web.create.borderless")}</span>
              </label>
              <label className="flex items-center gap-2 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.audio_enabled ?? true}
                  disabled={!canCreate("create_audio")}
                  onChange={(e) => setForm({ ...form, audio_enabled: e.target.checked })}
                  className="h-4 w-4 accent-violet-500"
                />
                <span>{t("web.create.enableAudio")}</span>
              </label>
              <label className="flex items-center gap-2 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.network_enabled ?? true}
                  disabled={!canCreate("create_network")}
                  onChange={(e) => setForm({ ...form, network_enabled: e.target.checked })}
                  className="h-4 w-4 accent-violet-500"
                />
                <span>{t("web.create.enableNetwork")}</span>
              </label>
              <label className="flex items-center gap-2 rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(form.logs_enabled)}
                  disabled={!canCreate("create_logs")}
                  onChange={(e) => setForm({ ...form, logs_enabled: e.target.checked })}
                  className="h-4 w-4 accent-violet-500"
                />
                <span>{t("web.vmdetail.settings.logsEnabled")}</span>
              </label>
            </div>
          </div>
        )}

        {step === 3 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-white">{t("web.create.s3Heading")}</h2>
            <p className="text-xs text-slate-400">
              {t("web.create.networkNote")}
            </p>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.networkModeLabel")}
                </label>
                <div className="rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-slate-300">
                  {t("web.create.networkUserNat")}
                </div>
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.sshPortLabel")}
                </label>
                <input
                  type="number"
                  min={0}
                  max={65535}
                  value={form.ssh_port ?? 0}
                  disabled={!canCreate("create_ssh_port")}
                  onChange={(e) => setForm({ ...form, ssh_port: Number(e.target.value) })}
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
                />
              </div>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                {t("web.create.forwardsLabel")}
              </label>
              <textarea
                rows={3}
                value={forwardsText}
                disabled={!canCreate("create_forward")}
                onChange={(e) => setForwardsText(e.target.value)}
                placeholder={"tcp:0.0.0.0:1445-:445\ntcp:127.0.0.1:2222-:22"}
                className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 font-mono text-xs text-white placeholder-slate-500"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                {t("web.create.forwardsHelp")}
              </p>
            </div>

            <details className="rounded-xl border border-[#292A3A] bg-[#090A10] p-3.5">
              <summary className="cursor-pointer text-xs font-semibold text-slate-200 select-none">
                {t("web.create.advancedMac")}
              </summary>
              <div className="mt-3">
                <label className="mb-1.5 block text-xs font-medium text-slate-300">
                  {t("web.create.macLabel")}
                </label>
                <input
                  type="text"
                  value={form.mac_address || ""}
                  disabled={!canCreate("create_mac")}
                  onChange={(e) => setForm({ ...form, mac_address: e.target.value })}
                  placeholder="52:54:00:12:34:56"
                  className="w-full rounded-xl border border-[#292A3A] bg-[#141520] px-3 py-2 text-sm text-white"
                />
              </div>
            </details>
          </div>
        )}

        {step === 4 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-white">{t("web.create.s4Heading")}</h2>
            <label className="flex items-center gap-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-sm text-slate-200 cursor-pointer">
              <input
                type="checkbox"
                checked={form.remote_access}
                onChange={(e) => setForm({ ...form, remote_access: e.target.checked })}
                className="h-4 w-4 accent-violet-500"
              />
              <div>
                <div className="font-medium">{t("web.create.remoteAccessLabel")}</div>
                <div className="text-xs text-slate-400">
                  {t("web.create.remoteAccessDesc")}
                </div>
              </div>
            </label>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                {t("web.create.protocolLabel")}
              </label>
              <select
                value={form.remote_protocol}
                onChange={(e) =>
                  setForm({
                    ...form,
                    remote_protocol: e.target.value as CreateVmPayload["remote_protocol"],
                  })
                }
                className="w-full rounded-xl border border-[#292A3A] bg-[#090A10] px-3 py-2 text-sm text-white"
              >
                <option value="mjpeg-xdotool">{t("web.create.protocolMjpeg")}</option>
                <option value="novnc">{t("web.create.protocolNovnc")}</option>
                <option value="spice">{t("web.create.protocolSpice")}</option>
              </select>
            </div>
          </div>
        )}

        {step === 5 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-white">{t("web.create.s5Heading")}</h2>
            <div className="grid grid-cols-2 gap-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs sm:grid-cols-3">
              <div><span className="text-slate-400">{t("web.create.reviewName")}</span> <strong className="text-white">{form.name}</strong></div>
              <div><span className="text-slate-400">{t("web.create.reviewMacos")}</span> <strong className="text-white">{isGoldenGate ? t("web.create.releaseGoldenGate") : form.macos_release}</strong></div>
              {isGoldenGate && (
                <div className="sm:col-span-3"><span className="text-slate-400">{t("web.create.reviewIpsw")}</span> <strong className="break-all text-white">{form.ipsw}</strong></div>
              )}
              <div><span className="text-slate-400">{t("web.create.reviewVcpus")}</span> <strong className="text-white">{form.cpus}</strong></div>
              <div><span className="text-slate-400">{t("web.create.reviewMemory")}</span> <strong className="text-white">{requestedRamGb} GB</strong></div>
              <div><span className="text-slate-400">{t("web.create.reviewDisk")}</span> <strong className="text-white">{form.disk_size_gb} GB</strong></div>
              <div><span className="text-slate-400">{t("web.create.reviewGpu")}</span> <strong className="text-white">{form.gpu_name || t("web.create.gpuAutoShort")}</strong></div>
              <div><span className="text-slate-400">{t("web.create.reviewNetwork")}</span> <strong className="text-white">user-nat{forwardsText.trim() ? ` + ${forwardsText.split(/\r?\n/).filter((l) => l.trim()).length} forward(s)` : ""}</strong></div>
              <div><span className="text-slate-400">{t("web.create.reviewConsole")}</span> <strong className="text-white">{form.remote_access ? form.remote_protocol : t("web.create.disabled")}</strong></div>
            </div>
          </div>
        )}

        {/* Footer nav */}
        <div className="mt-6 flex items-center justify-between border-t border-[#292A3A] pt-4">
          <Button
            variant="ghost"
            onClick={() => (step === 1 ? onCancel() : setStep((s) => s - 1))}
          >
            <ChevronLeft className="h-4 w-4" />
            {step === 1 ? t("web.common.cancel") : t("web.common.back")}
          </Button>

          {step < 5 ? (
            <Button
              variant="primary"
              disabled={(step === 1 && (!nameValid || ggIpswMissing)) || (step === 2 && (cpuExceeds || ramExceeds || diskExceeds))}
              onClick={() => setStep((s) => s + 1)}
            >
              {t("web.create.next")}
              <ChevronRight className="h-4 w-4" />
            </Button>
          ) : (
            <Button variant="primary" loading={submitting} onClick={handleSubmit}>
              {t("web.create.submit")}
            </Button>
          )}
        </div>
      </Card>
    </div>
  );
}
