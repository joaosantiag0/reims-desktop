export type VmStatus =
  | "running"
  | "stopped"
  | "starting"
  | "stopping"
  | "restarting"
  | "suspended"
  | "error";

export type DesktopState = "running" | "suspended" | "unavailable";

export interface DesktopStatus {
  state: DesktopState;
  suspended: boolean;
  restore_available: boolean;
}

export interface DesktopRestoreResult {
  ok: boolean;
  restored: boolean;
  state: DesktopState;
}

export interface VmInfo {
  name: string;
  status: VmStatus;
  cpus: number;
  memory_mib: number;
  memory_gib: number;
  disk_path: string | null;
  disk_size_gb: number | null;
  graphics: string;
  gpu_name: string | null;
  macos_version: string;
  ssh_port: number | null;
  pid: number | null;
  // Optional/mocked enriched fields when not provided by reims-ctl:
  ip_address?: string | null;
  uptime_seconds?: number | null;
  remote_access_enabled?: boolean;
  description?: string;
}

export interface HostOverview {
  hostname: string;
  os: string;
  cpu: {
    model: string | null;
    cores: number;
    threads: number;
    temp_celsius: number | null;
  };
  memory: {
    total_bytes: number | null;
    used_bytes: number | null;
    available_bytes: number | null;
    vm_reserved_bytes: number;
  };
  storage: {
    total_bytes: number;
    used_bytes: number;
    available_bytes: number;
    vm_used_bytes: number;
    volumes_count: number;
  };
}

export interface DoctorHealth {
  kvm_ok: boolean;
  kvm_details: string;
  udmabuf_ok: boolean;
  udmabuf_details: string;
  vulkan_ok: boolean;
  vulkan_details: string;
  qemu_ok: boolean;
  qemu_details: string;
  all_ok: boolean;
}

export interface GpuDevice {
  name: string;
  vendor_id: string;
  device_id: string;
  id_string: string;
  is_default: boolean;
}

export interface StatsSample {
  timestamp: number;
  cpu_percent: number;
  ram_percent: number;
  ram_used_gb: number;
  ram_total_gb: number;
  // Optional telemetry (null when backend/sensor does not expose it):
  cpu_temp_celsius: number | null;
  gpu_temp_celsius: number | null;
  gpu_percent: number | null;
  disk_io_mbps: number | null;
  net_mbps: number | null;
}

export interface CreateVmPayload {
  name: string;
  macos_release: string;
  cpus: number;
  memory_mib: number;
  disk_size_gb: number;
  gpu_name: string | null;
  offline_installer?: boolean;
  custom_installer_path?: string;
  existing_disk_path?: string;
  disk_mode?: "copy" | "in-place";
  opencore_path?: string;
  ipsw?: string;
  graphics?: "reims-vgpu" | "vmware-svga";
  displays?: number;
  resolution?: string;
  refresh_rate?: string;
  borderless?: boolean;
  audio_enabled?: boolean;
  network_enabled?: boolean;
  ssh_port?: number;
  mac_address?: string;
  forwards?: string[];
  prev_lang?: string;
  logs_enabled?: boolean;
  vgpu_version?: string;
  // Extended wizard fields (stored client-side until backend supports them):
  description?: string;
  storage_type?: "qcow2" | "raw";
  network_mode?: "user-nat" | "bridge";
  ip_mode?: "dhcp" | "static";
  static_ip?: string;
  remote_access?: boolean;
  remote_protocol?: "mjpeg-xdotool" | "novnc" | "spice" | "vnc";
}

export interface CreationTask {
  task_id: string;
  progress: number;
  message: string;
  log: string[];
  done: boolean;
  ok: boolean;
  vm_name: string;
}

export interface ConsoleInfo {
  available: boolean;
  name: string;
  stream_url?: string;
  input_url?: string;
  width?: number;
  height?: number;
  reason?: string;
}

export interface VmSettings {
  cpus: number;
  memory_mib: number;
  graphics: "reims-vgpu" | "vmware-svga";
  gpu_name: string | null;
  displays: number;
  resolution: string;
  refresh_rate: string;
  borderless: boolean;
  capture: boolean;
  audio_enabled: boolean;
  audio_backend: string;
  network_enabled: boolean;
  ssh_port: number;
  mac_address: string;
  forwards: string[];
  disk_controller: "ahci" | "nvme" | "virtio";
  logs_enabled: boolean;
  log_level: string;
  stop_timeout_secs: number;
  extra_args: string;
  extra_env: Record<string, string>;
}

export interface VgpuCapabilities {
  version_id: string;
  binary?: string;
  backend?: string;
  commands: string[];
  flags: {
    create: string[];
    set: string[];
    start: string[];
    stop: string[];
    update_opencore: string[];
  };
  supports: Record<string, boolean>;
  probed?: boolean;
}

export interface VgpuVersion {
  id: string;
  label: string;
  source?: string;
  created_at?: string;
  repo?: string;
  commit?: string;
  qemu_system_x86_64?: string | null;
  reims_ctl?: string | null;
  golden_gate_kit?: string | null;
  has_qemu_system_x86_64?: boolean;
  has_reims_ctl?: boolean;
  capabilities?: VgpuCapabilities;
}

export interface VgpuTestResult {
  version: string;
  label: string;
  ok: boolean;
  detail: string;
  started: boolean;
  running: boolean;
  start_rc: number;
  duration_sec: number;
  log_tail: string[];
}

export interface VgpuTestReport {
  vm: string;
  results: VgpuTestResult[];
  winner: string | null;
  pinned?: string | null;
  report_path?: string;
}

export interface UsbDeviceInfo {
  id: string;
  name: string;
  port: string;
  attached: boolean;
}

export interface HostDiskInfo {
  path: string;
  name: string;
  attached: boolean;
}

export interface DownloadItem {
  name: string;
  size: string;
  what: string;
}

export interface VmSnapshot {
  id: string;
  vm_name: string;
  name: string;
  created_at: string;
  size_gb: number;
  size_bytes?: number;
  description: string;
  method?: "qmp" | "qemu-img" | "mock";
  mocked: boolean;
}

export interface VmBackup {
  id: string;
  vm_name: string;
  label: string;
  created_at: string;
  size_gb: number;
  size_bytes?: number;
  path: string;
  mocked: boolean;
}

export interface AlertRule {
  id: string;
  metric: "cpu" | "ram" | "storage" | "temp" | "vm_down" | "vm_start_fail";
  label: string;
  threshold: number;
  unit: string;
  enabled: boolean;
}

export interface ToastMessage {
  id: string;
  kind: "success" | "error" | "info";
  title: string;
  description?: string;
}

export interface WebSecurityStatus {
  auth_enabled: boolean;
  totp_enabled: boolean;
  service: {
    enabled: boolean;
    active: boolean;
    available: boolean;
    detail: string;
  };
}

export type NavPage =
  | "overview"
  | "vms"
  | "create"
  | "monitoring"
  | "remote"
  | "snapshots"
  | "settings"
  | "vm-detail";
