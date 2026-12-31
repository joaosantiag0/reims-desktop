import type {
  AlertRule,
  ConsoleInfo,
  CreateVmPayload,
  CreationTask,
  DesktopRestoreResult,
  DesktopStatus,
  DoctorHealth,
  DownloadItem,
  GpuDevice,
  HostDiskInfo,
  HostOverview,
  StatsSample,
  UsbDeviceInfo,
  VmBackup,
  VmInfo,
  VmSettings,
  VmSnapshot,
  VgpuCapabilities,
  VgpuTestReport,
  VgpuVersion,
  WebSecurityStatus,
} from "@/types/vm";

const TOKEN_KEY = "reims.token";

export function getStoredToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    sessionStorage.setItem(TOKEN_KEY, token);
  } else {
    sessionStorage.removeItem(TOKEN_KEY);
  }
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(data.error || data.detail || `HTTP ${res.status}`, res.status);
  }
  return data as T;
}

// ============================================================================
// INTEGRATED BACKEND ENDPOINTS (FastAPI -> reims-ctl / host sysfs)
// ============================================================================

export async function getAuthStatus(): Promise<{ auth_required: boolean; totp_required?: boolean }> {
  return request("/api/auth/status");
}

export async function login(
  password: string,
  totpCode?: string
): Promise<{
  token?: string;
  auth_required: boolean;
  totp_required?: boolean;
  requires_2fa?: boolean;
}> {
  const data = await request<{
    token?: string;
    auth_required: boolean;
    totp_required?: boolean;
    requires_2fa?: boolean;
  }>("/api/login", {
    method: "POST",
    body: JSON.stringify({
      password,
      ...(totpCode ? { totp_code: totpCode } : {}),
    }),
  });
  if (data.token) {
    setStoredToken(data.token);
  }
  return data;
}

export async function getWebSecurity(): Promise<WebSecurityStatus> {
  return request("/api/web-security");
}

export async function updateWebAuth(
  enabled: boolean,
  password?: string
): Promise<{ ok: boolean; auth_enabled: boolean; totp_enabled: boolean; token?: string | null }> {
  const data = await request<{
    ok: boolean;
    auth_enabled: boolean;
    totp_enabled: boolean;
    token?: string | null;
  }>("/api/web-security/auth", {
    method: "POST",
    body: JSON.stringify({ enabled, ...(password ? { password } : {}) }),
  });
  if (data.token) {
    setStoredToken(data.token);
  } else if (!data.auth_enabled) {
    setStoredToken(null);
  }
  return data;
}

export async function setupWeb2fa(): Promise<{ secret: string; otpauth_uri: string }> {
  return request("/api/web-security/2fa/setup", { method: "POST" });
}

export async function confirmWeb2fa(code: string): Promise<{ ok: boolean; totp_enabled: boolean }> {
  return request("/api/web-security/2fa/confirm", {
    method: "POST",
    body: JSON.stringify({ code }),
  });
}

export async function disableWeb2fa(): Promise<{ ok: boolean; totp_enabled: boolean }> {
  return request("/api/web-security/2fa/disable", { method: "POST" });
}

export async function disableWebService(): Promise<{ ok: boolean; detail: string }> {
  return request("/api/web-security/service/disable", { method: "POST" });
}

export async function logout(): Promise<void> {
  try {
    await request("/api/logout", { method: "POST" });
  } finally {
    setStoredToken(null);
  }
}

export async function listVms(): Promise<VmInfo[]> {
  const vms = await request<VmInfo[]>("/api/vms");
  return vms.map((vm) => ({
    ...vm,
    remote_access_enabled: true,
  }));
}

export async function createVm(payload: CreateVmPayload): Promise<{ task_id: string }> {
  return request("/api/vms", {
    method: "POST",
    body: JSON.stringify({
      name: payload.name,
      macos_release: payload.macos_release,
      cpus: payload.cpus,
      memory_mib: payload.memory_mib,
      disk_size_gb: payload.disk_size_gb,
      gpu_name: payload.gpu_name,
      offline_installer: payload.offline_installer,
      custom_installer_path: payload.custom_installer_path || null,
      existing_disk_path: payload.existing_disk_path || null,
      disk_mode: payload.disk_mode,
      opencore_path: payload.opencore_path || null,
      ipsw: payload.ipsw || null,
      graphics: payload.graphics,
      displays: payload.displays,
      resolution: payload.resolution,
      refresh_rate: payload.refresh_rate || null,
      borderless: payload.borderless,
      audio_enabled: payload.audio_enabled,
      network_enabled: payload.network_enabled,
      ssh_port: payload.ssh_port,
      mac_address: payload.mac_address || null,
      forwards: payload.forwards || [],
      prev_lang: payload.prev_lang || "",
      logs_enabled: payload.logs_enabled,
      vgpu_version: payload.vgpu_version || null,
    }),
  });
}

export async function getCreationTask(taskId: string): Promise<CreationTask> {
  return request(`/api/tasks/${encodeURIComponent(taskId)}`);
}

export async function startVm(name: string): Promise<void> {
  await request(`/api/vms/${encodeURIComponent(name)}/start`, { method: "POST" });
}

export async function stopVm(name: string, force = false): Promise<void> {
  await request(`/api/vms/${encodeURIComponent(name)}/stop?force=${force ? "true" : "false"}`, {
    method: "POST",
  });
}

export async function deleteVm(name: string): Promise<void> {
  await request(`/api/vms/${encodeURIComponent(name)}`, { method: "DELETE" });
}

export async function getHostOverview(): Promise<HostOverview> {
  return request("/api/host");
}

export async function getDoctor(): Promise<DoctorHealth> {
  return request("/api/doctor");
}

export async function getDesktopStatus(): Promise<DesktopStatus> {
  return request("/api/desktop");
}

export async function restoreDesktop(): Promise<DesktopRestoreResult> {
  return request("/api/desktop/restore", { method: "POST" });
}

export async function listGpus(): Promise<GpuDevice[]> {
  return request("/api/gpus");
}

function toOptionalNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function normalizeStatsSample(raw: Record<string, unknown>): StatsSample {
  return {
    timestamp: Date.now(),
    cpu_percent: Number(raw.cpu_percent ?? 0),
    ram_percent: Number(raw.ram_percent ?? 0),
    ram_used_gb: Number(raw.ram_used_gb ?? 0),
    ram_total_gb: Number(raw.ram_total_gb ?? 0),
    cpu_temp_celsius: toOptionalNumber(raw.cpu_temp_celsius),
    gpu_temp_celsius: toOptionalNumber(raw.gpu_temp_celsius),
    gpu_percent: toOptionalNumber(raw.gpu_percent),
    disk_io_mbps: toOptionalNumber(raw.disk_io_mbps),
    net_mbps: toOptionalNumber(raw.net_mbps),
  };
}

export async function getStats(): Promise<StatsSample> {
  const raw = await request<Record<string, unknown>>("/api/stats");
  return normalizeStatsSample(raw);
}

export async function getVmLogs(name: string, tail = 120, serial = false): Promise<string[]> {
  const res = await request<{ name: string; lines: string[] }>(
    `/api/vms/${encodeURIComponent(name)}/logs?tail=${tail}&serial=${serial ? "true" : "false"}`
  );
  return res.lines;
}

export async function insertInstaller(name: string, path: string): Promise<string> {
  const res = await request<{ ok: boolean; message: string }>(
    `/api/vms/${encodeURIComponent(name)}/installer`,
    { method: "POST", body: JSON.stringify({ path }) }
  );
  return res.message;
}

export async function ejectInstaller(name: string): Promise<string> {
  const res = await request<{ ok: boolean; message: string }>(
    `/api/vms/${encodeURIComponent(name)}/installer`,
    { method: "DELETE" }
  );
  return res.message;
}

export async function updateOpenCore(name: string, bootSelection?: boolean): Promise<string> {
  const res = await request<{ ok: boolean; message: string }>(
    `/api/vms/${encodeURIComponent(name)}/update-opencore`,
    {
      method: "POST",
      body: JSON.stringify(bootSelection === undefined ? {} : { boot_selection: bootSelection }),
    }
  );
  return res.message;
}

export async function listVmUsb(name: string): Promise<UsbDeviceInfo[]> {
  return request(`/api/vms/${encodeURIComponent(name)}/usb`);
}

export async function updateVmUsb(name: string, add: string[], remove: string[]): Promise<string> {
  const res = await request<{ ok: boolean; message: string }>(
    `/api/vms/${encodeURIComponent(name)}/usb`,
    { method: "POST", body: JSON.stringify({ add, remove }) }
  );
  return res.message;
}

export async function listVmDisks(name: string): Promise<HostDiskInfo[]> {
  return request(`/api/vms/${encodeURIComponent(name)}/disks`);
}

export async function updateVmDisks(name: string, add: string[], remove: string[]): Promise<string> {
  const res = await request<{ ok: boolean; message: string }>(
    `/api/vms/${encodeURIComponent(name)}/disks`,
    { method: "POST", body: JSON.stringify({ add, remove }) }
  );
  return res.message;
}

export async function resizeVmDisk(
  name: string,
  payload: { add_gb?: number; new_size_gb?: number }
): Promise<{ ok: boolean; name: string; disk_size_gb: number; message: string }> {
  return request(`/api/vms/${encodeURIComponent(name)}/disk/resize`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function generateVmReport(name: string): Promise<string> {
  const res = await request<{ ok: boolean; path: string }>(
    `/api/vms/${encodeURIComponent(name)}/report`,
    { method: "POST" }
  );
  return res.path;
}

export async function listDownloads(): Promise<DownloadItem[]> {
  return request("/api/downloads");
}

export async function deleteDownload(itemName: string): Promise<string> {
  const res = await request<{ ok: boolean; message: string }>(
    `/api/downloads/${encodeURIComponent(itemName)}`,
    { method: "DELETE" }
  );
  return res.message;
}

export async function getVmSettings(name: string): Promise<VmSettings> {
  return request(`/api/vms/${encodeURIComponent(name)}/settings`);
}

export async function updateVmSettings(
  name: string,
  settings: Partial<VmSettings>
): Promise<VmSettings> {
  return request(`/api/vms/${encodeURIComponent(name)}/settings`, {
    method: "PATCH",
    body: JSON.stringify(settings),
  });
}

export async function listVgpuVersions(): Promise<VgpuVersion[]> {
  return request("/api/vgpu/versions");
}

export async function getVgpuCapabilities(version?: string): Promise<VgpuCapabilities> {
  const query = version ? `?version=${encodeURIComponent(version)}` : "";
  return request(`/api/vgpu/capabilities${query}`);
}

export async function getVmCapabilities(name: string): Promise<VgpuCapabilities> {
  return request(`/api/vms/${encodeURIComponent(name)}/vgpu-capabilities`);
}

export async function getVgpuDefault(): Promise<{ version: string | null }> {
  return request("/api/vgpu/default");
}

export async function setVgpuDefault(version: string | null): Promise<{ ok: boolean; version: string | null }> {
  return request("/api/vgpu/default", {
    method: "POST",
    body: JSON.stringify({ version }),
  });
}

export async function getVmVersion(name: string): Promise<{ name: string; version: string | null }> {
  return request(`/api/vms/${encodeURIComponent(name)}/vgpu-version`);
}

export async function setVmVersion(
  name: string,
  version: string | null
): Promise<{ ok: boolean; name: string; version: string | null }> {
  return request(`/api/vms/${encodeURIComponent(name)}/vgpu-version`, {
    method: "POST",
    body: JSON.stringify({ version }),
  });
}

export async function testVmVersions(
  name: string,
  versions: string[],
  bootWait = 25,
  pinBest = false
): Promise<VgpuTestReport> {
  return request(`/api/vms/${encodeURIComponent(name)}/vgpu-test`, {
    method: "POST",
    body: JSON.stringify({ versions, boot_wait: bootWait, headless: true, pin_best: pinBest }),
  });
}

export async function getConsoleInfo(name: string): Promise<ConsoleInfo> {
  return request(`/api/vms/${encodeURIComponent(name)}/console`);
}

export async function sendConsoleInput(
  inputUrl: string,
  payload: Record<string, unknown>
): Promise<void> {
  await request(inputUrl, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function buildStreamUrl(streamUrl: string): string {
  const token = getStoredToken();
  if (!token) return streamUrl;
  const sep = streamUrl.includes("?") ? "&" : "?";
  return `${streamUrl}${sep}token=${encodeURIComponent(token)}`;
}

export function openStatsSocket(
  onSample: (sample: StatsSample) => void,
  onStatusChange: (connected: boolean) => void
): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let timer: number | null = null;

  const connect = () => {
    if (closed) return;
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const token = getStoredToken();
    const tokenQ = token ? `?token=${encodeURIComponent(token)}` : "";
    ws = new WebSocket(`${proto}://${window.location.host}/api/ws/stats${tokenQ}`);
    ws.onopen = () => onStatusChange(true);
    ws.onmessage = (ev) => {
      try {
        const d = JSON.parse(ev.data) as Record<string, unknown>;
        onSample(normalizeStatsSample(d));
      } catch {
        // ignore malformed frames
      }
    };
    ws.onclose = () => {
      onStatusChange(false);
      if (!closed) {
        timer = window.setTimeout(connect, 4000);
      }
    };
  };

  connect();
  return () => {
    closed = true;
    if (timer !== null) window.clearTimeout(timer);
    if (ws) ws.close();
  };
}

export async function listSnapshots(vmName?: string): Promise<VmSnapshot[]> {
  const qs = vmName ? `?vm_name=${encodeURIComponent(vmName)}` : "";
  return request(`/api/snapshots${qs}`);
}

export async function createSnapshot(
  vmName: string,
  name: string,
  description: string
): Promise<VmSnapshot> {
  return request(`/api/vms/${encodeURIComponent(vmName)}/snapshots`, {
    method: "POST",
    body: JSON.stringify({ name, description }),
  });
}

export async function restoreSnapshot(vmName: string, snapId: string): Promise<void> {
  await request(
    `/api/vms/${encodeURIComponent(vmName)}/snapshots/${encodeURIComponent(snapId)}/restore`,
    { method: "POST" }
  );
}

export async function deleteSnapshot(vmName: string, snapId: string): Promise<void> {
  await request(
    `/api/vms/${encodeURIComponent(vmName)}/snapshots/${encodeURIComponent(snapId)}`,
    { method: "DELETE" }
  );
}

export async function listBackups(vmName?: string): Promise<VmBackup[]> {
  const qs = vmName ? `?vm_name=${encodeURIComponent(vmName)}` : "";
  return request(`/api/backups${qs}`);
}

export async function createBackup(vmName: string, label: string): Promise<VmBackup> {
  return request(`/api/vms/${encodeURIComponent(vmName)}/backups`, {
    method: "POST",
    body: JSON.stringify({ label }),
  });
}

export async function restoreBackup(vmName: string, backupId: string): Promise<void> {
  await request(
    `/api/vms/${encodeURIComponent(vmName)}/backups/${encodeURIComponent(backupId)}/restore`,
    { method: "POST" }
  );
}

export async function deleteBackup(vmName: string, backupId: string): Promise<void> {
  await request(
    `/api/vms/${encodeURIComponent(vmName)}/backups/${encodeURIComponent(backupId)}`,
    { method: "DELETE" }
  );
}

// ============================================================================
// NOT YET INTEGRATED WITH BACKEND (explicit client-side mocks / localStorage)
// ============================================================================

const ALERTS_KEY = "reims.mock.alerts";

export async function restartVm(name: string): Promise<void> {
  // Uses real stop + start sequence against reims-ctl.
  await stopVm(name, false);
  await startVm(name);
}

export async function suspendVm(name: string): Promise<void> {
  // NOT INTEGRATED IN BACKEND: reims-ctl does not yet expose `pause/suspend`
  // via QMP; falls back to graceful stop until QMP savevm is wired.
  await stopVm(name, false);
}

export function getAlertRules(): AlertRule[] {
  // NOT INTEGRATED IN BACKEND: client-side alert thresholds.
  try {
    const raw = localStorage.getItem(ALERTS_KEY);
    if (raw) return JSON.parse(raw);
  } catch {
    // ignore
  }
  return [
    { id: "cpu-high", metric: "cpu", label: "CPU above the limit", threshold: 85, unit: "%", enabled: true },
    { id: "ram-high", metric: "ram", label: "Critical RAM usage", threshold: 90, unit: "%", enabled: true },
    { id: "disk-high", metric: "storage", label: "Critical storage", threshold: 85, unit: "%", enabled: true },
    { id: "temp-high", metric: "temp", label: "High temperature", threshold: 88, unit: "°C", enabled: false },
    { id: "vm-down", metric: "vm_down", label: "VM unavailable", threshold: 1, unit: "evt", enabled: true },
    { id: "vm-fail", metric: "vm_start_fail", label: "VM failed to start", threshold: 1, unit: "evt", enabled: true },
  ];
}

export function saveAlertRules(rules: AlertRule[]): void {
  localStorage.setItem(ALERTS_KEY, JSON.stringify(rules));
}
