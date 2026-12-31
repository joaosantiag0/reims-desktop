import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Copy,
  Cpu,
  Download,
  Info,
  KeyRound,
  Lock,
  PowerOff,
  Shield,
  Trash2,
  XCircle,
} from "lucide-react";
import { Button, Card, ConfirmModal } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import type { LangCode, SystemLanguageChoice } from "@/i18n";
import * as api from "@/services/api";
import type {
  DoctorHealth,
  DownloadItem,
  GpuDevice,
  HostOverview,
  ToastMessage,
  WebSecurityStatus,
} from "@/types/vm";

const ABOUT_CREDITS = [
  {
    titleKey: "about.credit.reims_desktop_title",
    descKey: "about.credit.reims_desktop_desc",
    url: "https://github.com/joaosantiag0/reims-desktop",
  },
  {
    titleKey: "about.credit.reims_vgpu_title",
    descKey: "about.credit.reims_vgpu_desc",
    url: "https://github.com/steelbrain/reims-vgpu",
  },
  {
    titleKey: "about.credit.tqmane_reims_vgpu_title",
    descKey: "about.credit.tqmane_reims_vgpu_desc",
    url: "https://github.com/tqmane/reims-vgpu",
  },
  {
    titleKey: "about.credit.qemu_reims_vgpu_title",
    descKey: "about.credit.qemu_reims_vgpu_desc",
    url: "https://github.com/tqmane/qemu-reims-vgpu",
  },
  {
    titleKey: "about.credit.reims_golden_gate_title",
    descKey: "about.credit.reims_golden_gate_desc",
    url: "https://github.com/tqmane/reims-golden-gate",
  },
  {
    titleKey: "about.credit.liberator_title",
    descKey: "about.credit.liberator_desc",
    url: "https://github.com/nullmoth/liberator",
  },
  {
    titleKey: "about.credit.reims_manager_title",
    descKey: "about.credit.reims_manager_desc",
    url: "https://github.com/tqmane/reims-manager",
  },
  {
    titleKey: "about.credit.opencore_title",
    descKey: "about.credit.opencore_desc",
    url: "https://github.com/acidanthera/OpenCorePkg",
  },
];

export function SettingsPage({
  host,
  doctor,
  gpus,
  onAuthChanged,
  onToast,
}: {
  host: HostOverview | null;
  doctor: DoctorHealth | null;
  gpus: GpuDevice[];
  onAuthChanged?: (authRequired: boolean) => void;
  onToast?: (kind: ToastMessage["kind"], title: string, description?: string) => void;
}) {
  const { t, lang, followingSystem, setLanguage } = useI18n();
  const [downloads, setDownloads] = useState<DownloadItem[]>([]);
  const [busyName, setBusyName] = useState<string | null>(null);

  const [webSec, setWebSec] = useState<WebSecurityStatus | null>(null);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [password, setPassword] = useState("");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [savingAuth, setSavingAuth] = useState(false);

  const [totpSetup, setTotpSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [busy2fa, setBusy2fa] = useState(false);

  const [confirmDisableWeb, setConfirmDisableWeb] = useState(false);
  const [disablingWeb, setDisablingWeb] = useState(false);

  const loadDownloads = async () => {
    try {
      setDownloads(await api.listDownloads());
    } catch {
      setDownloads([]);
    }
  };

  const loadWebSecurity = async () => {
    try {
      const sec = await api.getWebSecurity();
      setWebSec(sec);
      setAuthEnabled(sec.auth_enabled);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadDownloads();
    loadWebSecurity();
  }, []);

  const handleDeleteDownload = async (name: string) => {
    setBusyName(name);
    try {
      await api.deleteDownload(name);
      await loadDownloads();
    } finally {
      setBusyName(null);
    }
  };

  const handleSaveAuth = async () => {
    if (authEnabled && password && password !== passwordConfirm) {
      onToast?.("error", t("web.settings.password_mismatch"));
      return;
    }
    if (authEnabled && !password && !webSec?.auth_enabled) {
      onToast?.("error", t("web.settings.password_required"));
      return;
    }
    setSavingAuth(true);
    try {
      const res = await api.updateWebAuth(authEnabled, password || undefined);
      setPassword("");
      setPasswordConfirm("");
      if (!res.auth_enabled) {
        setTotpSetup(null);
      }
      onAuthChanged?.(res.auth_enabled);
      await loadWebSecurity();
      onToast?.(
        "success",
        res.auth_enabled
          ? t("web.settings.auth_enabled_toast")
          : t("web.settings.auth_disabled_toast")
      );
    } catch (e) {
      onToast?.("error", t("web.settings.auth_save_error"), String(e));
    } finally {
      setSavingAuth(false);
    }
  };

  const handleBegin2fa = async () => {
    setBusy2fa(true);
    try {
      const data = await api.setupWeb2fa();
      setTotpSetup(data);
      setTotpCode("");
    } catch (e) {
      onToast?.("error", t("web.settings.twofa_begin_error"), String(e));
    } finally {
      setBusy2fa(false);
    }
  };

  const handleConfirm2fa = async () => {
    setBusy2fa(true);
    try {
      await api.confirmWeb2fa(totpCode);
      setTotpSetup(null);
      setTotpCode("");
      await loadWebSecurity();
      onToast?.("success", t("web.settings.twofa_enabled_toast"));
    } catch (e) {
      onToast?.("error", t("web.settings.twofa_invalid_code"), String(e));
    } finally {
      setBusy2fa(false);
    }
  };

  const handleDisable2fa = async () => {
    setBusy2fa(true);
    try {
      await api.disableWeb2fa();
      setTotpSetup(null);
      await loadWebSecurity();
      onToast?.("success", t("web.settings.twofa_disabled_toast"));
    } catch (e) {
      onToast?.("error", t("web.settings.twofa_disable_error"), String(e));
    } finally {
      setBusy2fa(false);
    }
  };

  const handleDisableWeb = async () => {
    setDisablingWeb(true);
    try {
      await api.disableWebService();
      setConfirmDisableWeb(false);
      onToast?.(
        "info",
        t("web.settings.web_disabled_toast_title"),
        t("web.settings.web_disabled_toast_desc")
      );
      await loadWebSecurity();
    } catch (e) {
      onToast?.("error", t("web.settings.web_disable_error"), String(e));
    } finally {
      setDisablingWeb(false);
    }
  };

  const copyText = (text: string, label: string) => {
    navigator.clipboard?.writeText(text);
    onToast?.("info", t("web.settings.copy_copied", { label }));
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-white">{t("web.settings.title")}</h1>
        <p className="text-xs text-slate-400">{t("web.settings.subtitle")}</p>
      </div>

      <Card className="p-5 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          {t("web.settings.language_label")}
        </div>
        <select
          value={followingSystem ? "system" : lang}
          onChange={(e) =>
            setLanguage(e.target.value as LangCode | SystemLanguageChoice)
          }
          aria-label={t("web.settings.language_label")}
          className="rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
        >
          <option value="system">{t("web.settings.language_system")}</option>
          <option value="en_US">English</option>
          <option value="pt_BR">Português (BR)</option>
          <option value="es_ES">Español</option>
        </select>
        <p className="text-xs text-slate-400">{t("web.settings.language_help")}</p>
      </Card>

      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Lock className="h-4 w-4 text-violet-400" />
            {t("web.settings.security_section")}
          </div>
          <Button
            variant="danger"
            size="sm"
            onClick={() => setConfirmDisableWeb(true)}
            disabled={webSec?.service.enabled === false}
          >
            <PowerOff className="h-3.5 w-3.5" />
            {webSec?.service.enabled === false
              ? t("web.settings.web_disabled")
              : t("web.settings.disable_web")}
          </Button>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="space-y-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-white">{t("web.settings.auth_section")}</span>
              <label className="flex cursor-pointer items-center gap-2 text-slate-300">
                <input
                  type="checkbox"
                  checked={authEnabled}
                  onChange={(e) => setAuthEnabled(e.target.checked)}
                  className="h-4 w-4 accent-violet-500"
                />
                {authEnabled ? t("web.settings.enabled") : t("web.settings.disabled")}
              </label>
            </div>

            {authEnabled && (
              <div className="space-y-2.5 pt-1">
                <div>
                  <label className="mb-1 block text-slate-400">
                    {t("web.settings.new_password_label")}
                  </label>
                  <input
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={
                      webSec?.auth_enabled
                        ? t("web.settings.password_keep_placeholder")
                        : t("web.settings.password_placeholder")
                    }
                    className="w-full rounded-lg border border-[#292A3A] bg-[#11121B] px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">
                    {t("web.settings.confirm_password_label")}
                  </label>
                  <input
                    type="password"
                    value={passwordConfirm}
                    onChange={(e) => setPasswordConfirm(e.target.value)}
                    placeholder={t("web.settings.confirm_password_placeholder")}
                    className="w-full rounded-lg border border-[#292A3A] bg-[#11121B] px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                  />
                </div>
              </div>
            )}

            <div className="pt-1">
              <Button variant="primary" size="sm" loading={savingAuth} onClick={handleSaveAuth}>
                {t("web.settings.save_auth")}
              </Button>
            </div>
          </div>

          <div className="space-y-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-medium text-white">
                <KeyRound className="h-3.5 w-3.5 text-emerald-400" />
                {t("web.settings.twofa_section")}
              </div>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] ${
                  webSec?.totp_enabled
                    ? "border border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                    : "border border-slate-700 bg-slate-800/60 text-slate-400"
                }`}
              >
                {webSec?.totp_enabled
                  ? t("web.settings.status_active")
                  : t("web.settings.status_disabled")}
              </span>
            </div>

            {!webSec?.auth_enabled ? (
              <p className="text-slate-500">{t("web.settings.twofa_requires_auth")}</p>
            ) : webSec.totp_enabled ? (
              <div className="space-y-2">
                <p className="text-slate-400">{t("web.settings.twofa_login_hint")}</p>
                <Button variant="danger" size="sm" loading={busy2fa} onClick={handleDisable2fa}>
                  {t("web.settings.disable_2fa")}
                </Button>
              </div>
            ) : totpSetup ? (
              <div className="space-y-2.5">
                <div>
                  <div className="mb-1 text-slate-400">{t("web.settings.secret_label")}</div>
                  <div className="flex items-center gap-2">
                    <code className="flex-1 truncate rounded-lg border border-[#292A3A] bg-[#11121B] px-2.5 py-1.5 font-mono text-[11px] text-violet-300">
                      {totpSetup.secret}
                    </code>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => copyText(totpSetup.secret, t("web.settings.secret_copy_label"))}
                    >
                      <Copy className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
                <div>
                  <div className="mb-1 text-slate-400">{t("web.settings.otpauth_label")}</div>
                  <div className="flex items-center gap-2">
                    <code className="flex-1 truncate rounded-lg border border-[#292A3A] bg-[#11121B] px-2.5 py-1.5 font-mono text-[11px] text-slate-300">
                      {totpSetup.otpauth_uri}
                    </code>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => copyText(totpSetup.otpauth_uri, t("web.settings.otpauth_name"))}
                    >
                      <Copy className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
                <div className="flex items-center gap-2 pt-1">
                  <input
                    type="text"
                    inputMode="numeric"
                    value={totpCode}
                    onChange={(e) => setTotpCode(e.target.value)}
                    placeholder={t("web.settings.code_placeholder")}
                    className="flex-1 rounded-lg border border-[#292A3A] bg-[#11121B] px-3 py-1.5 font-mono text-xs text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                  />
                  <Button variant="primary" size="sm" loading={busy2fa} onClick={handleConfirm2fa}>
                    {t("web.settings.confirm_enable")}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                <p className="text-slate-400">{t("web.settings.twofa_hint")}</p>
                <Button variant="secondary" size="sm" loading={busy2fa} onClick={handleBegin2fa}>
                  {t("web.settings.setup_2fa")}
                </Button>
              </div>
            )}
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card className="p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Shield className="h-4 w-4 text-violet-400" />
            {t("web.settings.doctor_section")}
          </div>
          {doctor ? (
            <div className="space-y-2.5 text-xs">
              {[
                { name: "KVM (/dev/kvm)", ok: doctor.kvm_ok, detail: doctor.kvm_details },
                { name: "udmabuf (/dev/udmabuf)", ok: doctor.udmabuf_ok, detail: doctor.udmabuf_details },
                { name: "Vulkan", ok: doctor.vulkan_ok, detail: doctor.vulkan_details },
                { name: "QEMU (reims-vgpu)", ok: doctor.qemu_ok, detail: doctor.qemu_details },
              ].map((row) => (
                <div
                  key={row.name}
                  className="flex items-start justify-between gap-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-3"
                >
                  <div>
                    <div className="font-medium text-white">{row.name}</div>
                    <div className="mt-0.5 text-slate-400">{row.detail || "OK"}</div>
                  </div>
                  {row.ok ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                  ) : (
                    <XCircle className="h-4 w-4 shrink-0 text-rose-400" />
                  )}
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-500">{t("web.settings.loading_doctor")}</p>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Cpu className="h-4 w-4 text-blue-400" />
            {t("web.settings.gpus_section")}
          </div>
          {gpus.length === 0 ? (
            <p className="text-xs text-slate-500">{t("web.settings.no_gpus")}</p>
          ) : (
            <div className="space-y-2 text-xs">
              {gpus.map((g) => (
                <div
                  key={g.id_string}
                  className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] p-3"
                >
                  <div>
                    <div className="font-medium text-white">{g.name}</div>
                    <div className="mt-0.5 font-mono text-slate-400">{g.id_string}</div>
                  </div>
                  {g.is_default && (
                    <span className="rounded-md border border-violet-500/30 bg-violet-500/15 px-2 py-0.5 text-[11px] text-violet-300">
                      {t("web.settings.default_badge")}
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}

          <div className="mt-4 rounded-xl border border-[#292A3A] bg-[#090A10] p-3 text-xs text-slate-400">
            <div>
              <strong className="text-slate-200">{t("web.settings.hostname_label")}</strong>{" "}
              {host?.hostname || "—"}
            </div>
            <div className="mt-1">
              <strong className="text-slate-200">{t("web.settings.os_label")}</strong>{" "}
              {host?.os || "—"}
            </div>
            <div className="mt-1">
              <strong className="text-slate-200">{t("web.settings.legal_label")}</strong>{" "}
              {t("web.settings.legal_text")}
            </div>
          </div>
        </Card>
      </div>

      <Card className="p-5 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <Download className="h-4 w-4 text-emerald-400" />
          {t("web.settings.downloads_section")}
        </div>
        {downloads.length === 0 ? (
          <p className="text-xs text-slate-500">{t("web.settings.no_downloads")}</p>
        ) : (
          <div className="space-y-2 text-xs">
            {downloads.map((item) => (
              <div
                key={item.name}
                className="flex items-center justify-between rounded-xl border border-[#292A3A] bg-[#090A10] p-3"
              >
                <div>
                  <div className="font-medium text-white">{item.name}</div>
                  <div className="mt-0.5 text-slate-400">{item.size} {item.what ? `• ${item.what}` : ""}</div>
                </div>
                <Button
                  variant="danger"
                  size="sm"
                  loading={busyName === item.name}
                  onClick={() => handleDeleteDownload(item.name)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card className="p-5 space-y-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <Info className="h-4 w-4 text-violet-400" />
          {t("about.title")}
        </div>
        <div className="space-y-1 text-xs text-slate-400">
          <div>{t("about.version", { version: "0.1.0" })}</div>
          <p>{t("about.description")}</p>
        </div>
        <div className="rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs text-slate-300">
          {t("about.disclaimer")}
        </div>
        <div className="space-y-1">
          <div className="text-xs font-semibold text-slate-200">
            {t("about.credits_heading")}
          </div>
          <p className="text-xs text-slate-400">{t("about.credits_note")}</p>
        </div>
        <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-2">
          {ABOUT_CREDITS.map((credit) => (
            <a
              key={credit.url}
              href={credit.url}
              target="_blank"
              rel="noreferrer"
              className="block rounded-xl border border-[#292A3A] bg-[#090A10] p-3 text-xs transition-colors hover:border-violet-500/40 hover:bg-[#11131D]"
            >
              <div className="font-semibold text-violet-300">{t(credit.titleKey)}</div>
              <div className="mt-0.5 font-mono text-[11px] text-slate-500">{credit.url}</div>
              <div className="mt-1 text-slate-400">{t(credit.descKey)}</div>
            </a>
          ))}
        </div>
      </Card>

      <ConfirmModal
        open={confirmDisableWeb}
        title={t("web.settings.confirm_disable_title")}
        description={t("web.settings.confirm_disable_desc")}
        confirmLabel={t("web.settings.confirm_disable_label")}
        loading={disablingWeb}
        onCancel={() => setConfirmDisableWeb(false)}
        onConfirm={handleDisableWeb}
      />
    </div>
  );
}
