import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Copy,
  Cpu,
  Download,
  KeyRound,
  Lock,
  PowerOff,
  Shield,
  Trash2,
  XCircle,
} from "lucide-react";
import { Button, Card, ConfirmModal } from "@/components/ui/Primitives";
import * as api from "@/services/api";
import type {
  DoctorHealth,
  DownloadItem,
  GpuDevice,
  HostOverview,
  ToastMessage,
  WebSecurityStatus,
} from "@/types/vm";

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
      onToast?.("error", "As senhas não coincidem.");
      return;
    }
    if (authEnabled && !password && !webSec?.auth_enabled) {
      onToast?.("error", "Informe uma senha para ativar a autenticação.");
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
        res.auth_enabled ? "Autenticação web ativada" : "Autenticação web desativada"
      );
    } catch (e) {
      onToast?.("error", "Erro ao salvar autenticação", String(e));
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
      onToast?.("error", "Erro ao iniciar configuração 2FA", String(e));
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
      onToast?.("success", "2FA (TOTP) ativado com sucesso");
    } catch (e) {
      onToast?.("error", "Código 2FA inválido", String(e));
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
      onToast?.("success", "2FA desativado");
    } catch (e) {
      onToast?.("error", "Erro ao desativar 2FA", String(e));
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
        "Interface web desativada",
        "Para reativar, use o Reims Desktop Control ou systemctl enable --now reims-web.service."
      );
      await loadWebSecurity();
    } catch (e) {
      onToast?.("error", "Erro ao desativar interface web", String(e));
    } finally {
      setDisablingWeb(false);
    }
  };

  const copyText = (text: string, label: string) => {
    navigator.clipboard?.writeText(text);
    onToast?.("info", `${label} copiado para a área de transferência`);
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-white">Configurações & Diagnóstico</h1>
        <p className="text-xs text-slate-400">
          Segurança da interface web, estado dos drivers de virtualização, GPUs detectadas e informações do servidor.
        </p>
      </div>

      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Lock className="h-4 w-4 text-violet-400" />
            Segurança & Interface Web
          </div>
          <Button
            variant="danger"
            size="sm"
            onClick={() => setConfirmDisableWeb(true)}
            disabled={webSec?.service.enabled === false}
          >
            <PowerOff className="h-3.5 w-3.5" />
            {webSec?.service.enabled === false ? "Interface Web Desativada" : "Desativar Interface Web"}
          </Button>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="space-y-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-white">Autenticação por Senha</span>
              <label className="flex cursor-pointer items-center gap-2 text-slate-300">
                <input
                  type="checkbox"
                  checked={authEnabled}
                  onChange={(e) => setAuthEnabled(e.target.checked)}
                  className="h-4 w-4 accent-violet-500"
                />
                {authEnabled ? "Ativada" : "Desativada"}
              </label>
            </div>

            {authEnabled && (
              <div className="space-y-2.5 pt-1">
                <div>
                  <label className="mb-1 block text-slate-400">Nova senha de administrador</label>
                  <input
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={
                      webSec?.auth_enabled
                        ? "Deixe em branco para manter a senha atual"
                        : "Digite uma senha forte"
                    }
                    className="w-full rounded-lg border border-[#292A3A] bg-[#11121B] px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">Confirmar senha</label>
                  <input
                    type="password"
                    value={passwordConfirm}
                    onChange={(e) => setPasswordConfirm(e.target.value)}
                    placeholder="Repita a senha"
                    className="w-full rounded-lg border border-[#292A3A] bg-[#11121B] px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                  />
                </div>
              </div>
            )}

            <div className="pt-1">
              <Button variant="primary" size="sm" loading={savingAuth} onClick={handleSaveAuth}>
                Salvar autenticação
              </Button>
            </div>
          </div>

          <div className="space-y-3 rounded-xl border border-[#292A3A] bg-[#090A10] p-4 text-xs">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-medium text-white">
                <KeyRound className="h-3.5 w-3.5 text-emerald-400" />
                Autenticação em Dois Fatores (2FA / TOTP)
              </div>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] ${
                  webSec?.totp_enabled
                    ? "border border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                    : "border border-slate-700 bg-slate-800/60 text-slate-400"
                }`}
              >
                {webSec?.totp_enabled ? "Ativo" : "Desativado"}
              </span>
            </div>

            {!webSec?.auth_enabled ? (
              <p className="text-slate-500">
                Ative e salve a autenticação por senha primeiro para habilitar o 2FA.
              </p>
            ) : webSec.totp_enabled ? (
              <div className="space-y-2">
                <p className="text-slate-400">
                  O login na interface web exige senha e código TOTP de 6 dígitos.
                </p>
                <Button variant="danger" size="sm" loading={busy2fa} onClick={handleDisable2fa}>
                  Desativar 2FA
                </Button>
              </div>
            ) : totpSetup ? (
              <div className="space-y-2.5">
                <div>
                  <div className="mb-1 text-slate-400">Chave secreta (Base32):</div>
                  <div className="flex items-center gap-2">
                    <code className="flex-1 truncate rounded-lg border border-[#292A3A] bg-[#11121B] px-2.5 py-1.5 font-mono text-[11px] text-violet-300">
                      {totpSetup.secret}
                    </code>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => copyText(totpSetup.secret, "Chave secreta")}
                    >
                      <Copy className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
                <div>
                  <div className="mb-1 text-slate-400">URI otpauth:// (app autenticador):</div>
                  <div className="flex items-center gap-2">
                    <code className="flex-1 truncate rounded-lg border border-[#292A3A] bg-[#11121B] px-2.5 py-1.5 font-mono text-[11px] text-slate-300">
                      {totpSetup.otpauth_uri}
                    </code>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => copyText(totpSetup.otpauth_uri, "URI otpauth")}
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
                    placeholder="Código de 6 dígitos"
                    className="flex-1 rounded-lg border border-[#292A3A] bg-[#11121B] px-3 py-1.5 font-mono text-xs text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                  />
                  <Button variant="primary" size="sm" loading={busy2fa} onClick={handleConfirm2fa}>
                    Confirmar e ativar
                  </Button>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                <p className="text-slate-400">
                  Adicione uma camada extra com Google Authenticator, Bitwarden ou Apple Passwords.
                </p>
                <Button variant="secondary" size="sm" loading={busy2fa} onClick={handleBegin2fa}>
                  Configurar 2FA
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
            Diagnóstico do Host (`reims-ctl doctor`)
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
            <p className="text-xs text-slate-500">Carregando diagnóstico...</p>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Cpu className="h-4 w-4 text-blue-400" />
            GPUs Físicas Detectadas
          </div>
          {gpus.length === 0 ? (
            <p className="text-xs text-slate-500">Nenhuma GPU detectada.</p>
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
                      Padrão
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}

          <div className="mt-4 rounded-xl border border-[#292A3A] bg-[#090A10] p-3 text-xs text-slate-400">
            <div><strong className="text-slate-200">Hostname:</strong> {host?.hostname || "—"}</div>
            <div className="mt-1"><strong className="text-slate-200">Sistema:</strong> {host?.os || "—"}</div>
            <div className="mt-1"><strong className="text-slate-200">Aviso legal:</strong> Reims Desktop é um projeto comunitário independente, sem afiliação com a Apple Inc. ou steelbrain/reims-vgpu.</div>
          </div>
        </Card>
      </div>

      <Card className="p-5 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <Download className="h-4 w-4 text-emerald-400" />
          Cache de Instaladores macOS (`reims-ctl downloads`)
        </div>
        {downloads.length === 0 ? (
          <p className="text-xs text-slate-500">Nenhum instalador ou IPSW em cache.</p>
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

      <ConfirmModal
        open={confirmDisableWeb}
        title="Desativar interface web?"
        description="O serviço reims-web.service será parado e desabilitado na porta 8006. Você poderá reativá-lo pelo Reims Desktop Control ou via terminal."
        confirmLabel="Desativar"
        loading={disablingWeb}
        onCancel={() => setConfirmDisableWeb(false)}
        onConfirm={handleDisableWeb}
      />
    </div>
  );
}
