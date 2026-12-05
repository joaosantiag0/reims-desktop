import { useCallback, useEffect, useRef, useState } from "react";
import { Header } from "@/components/layout/Header";
import { Sidebar } from "@/components/layout/Sidebar";
import { ConfirmModal, ToastContainer } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import { CreateVmPage } from "@/pages/CreateVmPage";
import { LoginPage } from "@/pages/LoginPage";
import { MonitoringPage } from "@/pages/MonitoringPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { RemoteConsolePage } from "@/pages/RemoteConsolePage";
import { SettingsPage } from "@/pages/SettingsPage";
import { SnapshotsPage } from "@/pages/SnapshotsPage";
import { VmDetailPage } from "@/pages/VmDetailPage";
import { VmsPage } from "@/pages/VmsPage";
import * as api from "@/services/api";
import type {
  DesktopStatus,
  DoctorHealth,
  GpuDevice,
  HostOverview,
  NavPage,
  StatsSample,
  ToastMessage,
  VmInfo,
} from "@/types/vm";

export function App() {
  const { t } = useI18n();
  const [authChecked, setAuthChecked] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);

  const [page, setPage] = useState<NavPage>("overview");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [selectedVmName, setSelectedVmName] = useState<string | null>(null);
  const [consoleVmName, setConsoleVmName] = useState<string | null>(null);

  const [vms, setVms] = useState<VmInfo[]>([]);
  const [host, setHost] = useState<HostOverview | null>(null);
  const [doctor, setDoctor] = useState<DoctorHealth | null>(null);
  const [gpus, setGpus] = useState<GpuDevice[]>([]);
  const [desktopStatus, setDesktopStatus] = useState<DesktopStatus | null>(null);
  const [restoringDesktop, setRestoringDesktop] = useState(false);
  const autoRestoreRef = useRef(false);
  const [statsHistory, setStatsHistory] = useState<StatsSample[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busyMap, setBusyMap] = useState<Record<string, string | null>>({});
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null);
  const [showFirstTimeAuth, setShowFirstTimeAuth] = useState<boolean>(
    () => !window.localStorage.getItem("reims_web_onboarding_done")
  );
  const [firstTimePassword, setFirstTimePassword] = useState("");
  const [firstTimeConfirm, setFirstTimeConfirm] = useState("");
  const [savingFirstTimeAuth, setSavingFirstTimeAuth] = useState(false);

  const addToast = useCallback(
    (kind: ToastMessage["kind"], title: string, description?: string) => {
      const id = `${Date.now()}-${Math.random()}`;
      setToasts((prev) => [...prev.slice(-4), { id, kind, title, description }]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((toast) => toast.id !== id));
      }, 4500);
    },
    []
  );

  const checkAuth = useCallback(async () => {
    try {
      const status = await api.getAuthStatus();
      setAuthRequired(status.auth_required);
      if (!status.auth_required) {
        setAuthenticated(true);
      } else if (api.getStoredToken()) {
        await api.listVms();
        setAuthenticated(true);
      } else {
        setAuthenticated(false);
      }
    } catch {
      setAuthenticated(false);
    } finally {
      setAuthChecked(true);
    }
  }, []);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  const refreshAll = useCallback(async () => {
    try {
      const [vmList, hostData, doctorData, gpuList, desktopData] = await Promise.all([
        api.listVms(),
        api.getHostOverview(),
        api.getDoctor(),
        api.listGpus(),
        api.getDesktopStatus().catch(() => null),
      ]);
      setVms(vmList);
      setHost(hostData);
      setDoctor(doctorData);
      setGpus(gpuList);
      setDesktopStatus(desktopData);
      // Nothing running but the host desktop is still suspended: this is the
      // "VM ended while the Mac was shutting down" case — restore it once.
      if (desktopData?.suspended && !vmList.some((v) => v.status === "running") && !autoRestoreRef.current) {
        autoRestoreRef.current = true;
        api
          .restoreDesktop()
          .then((res) => {
            if (res.restored) {
              addToast("success", t("web.desktop.restored_title"), t("web.desktop.restored_desc"));
            }
            return api.getDesktopStatus();
          })
          .then(setDesktopStatus)
          .catch(() => undefined);
      }
    } catch (e) {
      if (e instanceof api.ApiError && e.status === 401) {
        setAuthenticated(false);
      }
    } finally {
      setLoading(false);
    }
  }, [addToast, t]);

  const handleRestoreDesktop = useCallback(async () => {
    setRestoringDesktop(true);
    try {
      const res = await api.restoreDesktop();
      if (res.restored) {
        addToast("success", t("web.desktop.restored_title"));
      } else if (res.state === "running") {
        addToast("info", t("web.desktop.already_running"));
      }
      setDesktopStatus(await api.getDesktopStatus());
    } catch (e) {
      addToast("error", t("web.desktop.restore_failed"), String(e));
    } finally {
      setRestoringDesktop(false);
    }
  }, [addToast, t]);

  useEffect(() => {
    if (!authenticated) return;
    refreshAll();
    const vmTimer = window.setInterval(refreshAll, 5000);
    const closeWs = api.openStatsSocket(
      (sample) => {
        setStatsHistory((prev) => [...prev.slice(-59), sample]);
      },
      (connected) => setWsConnected(connected)
    );
    return () => {
      window.clearInterval(vmTimer);
      closeWs();
    };
  }, [authenticated, refreshAll]);

  const runVmAction = async (
    name: string,
    action: string,
    fn: () => Promise<void>,
    successMsg: string
  ) => {
    setBusyMap((m) => ({ ...m, [name]: action }));
    try {
      await fn();
      addToast("success", successMsg);
      await refreshAll();
    } catch (e) {
      addToast("error", t("web.vm.action_error", { action: t(`web.vm.action.${action}`), name }), String(e));
    } finally {
      setBusyMap((m) => ({ ...m, [name]: null }));
    }
  };

  const handleOpenConsole = (name: string) => {
    setConsoleVmName(name);
    setPage("remote");
  };

  const handleSelectVm = (name: string) => {
    setSelectedVmName(name);
    setPage("vm-detail");
  };

  const handleLogout = async () => {
    await api.logout();
    setAuthenticated(false);
  };

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#090A10] text-sm text-slate-400">
        {t("web.connecting")}
      </div>
    );
  }

  if (!authenticated) {
    return <LoginPage onSuccess={() => setAuthenticated(true)} />;
  }

  const runningCount = vms.filter((v) => v.status === "running").length;
  const selectedVm = vms.find((v) => v.name === selectedVmName) || null;

  return (
    <div className="flex min-h-screen bg-[#090A10] text-slate-100">
      <Sidebar
        activePage={page}
        collapsed={sidebarCollapsed}
        wsConnected={wsConnected}
        hostname={host?.hostname || "localhost"}
        vmCount={vms.length}
        runningCount={runningCount}
        onNavigate={setPage}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header
          activePage={page}
          detailVmName={selectedVmName}
          wsConnected={wsConnected}
          authRequired={authRequired}
          desktop={desktopStatus}
          restoringDesktop={restoringDesktop}
          onNavigate={setPage}
          onLogout={handleLogout}
          onRestoreDesktop={handleRestoreDesktop}
        />

        <main className="flex-1 p-6">
          {page === "overview" && (
            <OverviewPage
              host={host}
              doctor={doctor}
              gpus={gpus}
              vms={vms}
              statsHistory={statsHistory}
              loading={loading}
              busyMap={busyMap}
              onNavigate={setPage}
              onSelectVm={handleSelectVm}
              onStartVm={(n) => runVmAction(n, "start", () => api.startVm(n), t("web.vm.started", { name: n }))}
              onStopVm={(n, f) => runVmAction(n, "stop", () => api.stopVm(n, f), t("web.vm.stopped", { name: n }))}
              onRestartVm={(n) => runVmAction(n, "restart", () => api.restartVm(n), t("web.vm.restarted", { name: n }))}
              onSuspendVm={(n) => runVmAction(n, "suspend", () => api.suspendVm(n), t("web.vm.suspended", { name: n }))}
              onOpenConsole={handleOpenConsole}
              onSnapshotVm={async (n) => {
                try {
                  const snap = await api.createSnapshot(n, `snap-${Date.now()}`, t("web.snapshot.quick_description"));
                  addToast("success", t("web.snapshot.created", { name: snap.name, vm: n }));
                } catch (e) {
                  addToast("error", t("web.snapshot.create_failed", { vm: n }), String(e));
                }
              }}
              onCloneVm={(n) =>
                addToast("info", t("web.vm.clone_title", { name: n }), t("web.vm.clone_unavailable"))
              }
              onDeleteVm={(n) => setDeleteTarget(n)}
            />
          )}

          {page === "vms" && (
            <VmsPage
              vms={vms}
              busyMap={busyMap}
              onNavigate={setPage}
              onSelectVm={handleSelectVm}
              onStartVm={(n) => runVmAction(n, "start", () => api.startVm(n), t("web.vm.started", { name: n }))}
              onStopVm={(n, f) => runVmAction(n, "stop", () => api.stopVm(n, f), t("web.vm.stopped", { name: n }))}
              onRestartVm={(n) => runVmAction(n, "restart", () => api.restartVm(n), t("web.vm.restarted", { name: n }))}
              onSuspendVm={(n) => runVmAction(n, "suspend", () => api.suspendVm(n), t("web.vm.suspended", { name: n }))}
              onOpenConsole={handleOpenConsole}
              onSnapshotVm={async (n) => {
                try {
                  const snap = await api.createSnapshot(n, `snap-${Date.now()}`, t("web.snapshot.quick_description"));
                  addToast("success", t("web.snapshot.created", { name: snap.name, vm: n }));
                } catch (e) {
                  addToast("error", t("web.snapshot.create_failed", { vm: n }), String(e));
                }
              }}
              onCloneVm={(n) =>
                addToast("info", t("web.vm.clone_title", { name: n }), t("web.vm.clone_unavailable"))
              }
              onDeleteVm={(n) => setDeleteTarget(n)}
            />
          )}

          {page === "create" && (
            <CreateVmPage
              host={host}
              gpus={gpus}
              onCreated={() => {
                refreshAll();
                setPage("vms");
              }}
              onCancel={() => setPage("overview")}
              onToast={addToast}
            />
          )}

          {page === "monitoring" && (
            <MonitoringPage
              host={host}
              vms={vms}
              statsHistory={statsHistory}
              onToast={addToast}
            />
          )}

          {page === "remote" && (
            <RemoteConsolePage
              vms={vms}
              initialVmName={consoleVmName}
              onToast={addToast}
            />
          )}

          {page === "snapshots" && <SnapshotsPage vms={vms} onToast={addToast} />}

          {page === "settings" && (
            <SettingsPage
              host={host}
              doctor={doctor}
              gpus={gpus}
              onAuthChanged={(required) => setAuthRequired(required)}
              onToast={addToast}
            />
          )}

          {page === "vm-detail" && selectedVm && (
            <VmDetailPage
              vm={selectedVm}
              host={host}
              gpus={gpus}
              statsHistory={statsHistory}
              onBack={() => setPage("vms")}
              onStart={(n) => runVmAction(n, "start", () => api.startVm(n), t("web.vm.started", { name: n }))}
              onStop={(n, f) => runVmAction(n, "stop", () => api.stopVm(n, f), t("web.vm.stopped", { name: n }))}
              onOpenConsole={handleOpenConsole}
              onRefresh={refreshAll}
              onToast={addToast}
            />
          )}
        </main>
      </div>

      <ConfirmModal
        open={Boolean(deleteTarget)}
        title={t("web.delete.title", { name: deleteTarget ?? "" })}
        description={t("web.delete.description")}
        confirmLabel={t("web.delete.confirm")}
        loading={Boolean(deleteTarget && busyMap[deleteTarget] === "delete")}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={async () => {
          if (!deleteTarget) return;
          const target = deleteTarget;
          await runVmAction(target, "delete", () => api.deleteVm(target), t("web.vm.deleted", { name: target }));
          setDeleteTarget(null);
          if (selectedVmName === target) setPage("vms");
        }}
      />

      <ToastContainer
        toasts={toasts}
        onDismiss={(id) => setToasts((prev) => prev.filter((toast) => toast.id !== id))}
      />

      {!authRequired && showFirstTimeAuth && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-2xl border border-[#292A3A] bg-[#141520] p-6 shadow-2xl">
            <h2 className="text-base font-semibold text-white">
              {t("web.onboarding.title")}
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              {t("web.onboarding.description")}
            </p>
            <div className="mt-4 space-y-3">
              <input
                type="password"
                value={firstTimePassword}
                onChange={(e) => setFirstTimePassword(e.target.value)}
                placeholder={t("web.onboarding.password_placeholder")}
                className="w-full rounded-lg border border-[#292A3A] bg-[#0B0C14] px-3 py-2 text-xs text-white placeholder-slate-500 outline-none focus:border-violet-500"
              />
              <input
                type="password"
                value={firstTimeConfirm}
                onChange={(e) => setFirstTimeConfirm(e.target.value)}
                placeholder={t("web.onboarding.confirm_placeholder")}
                className="w-full rounded-lg border border-[#292A3A] bg-[#0B0C14] px-3 py-2 text-xs text-white placeholder-slate-500 outline-none focus:border-violet-500"
              />
            </div>
            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={savingFirstTimeAuth}
                onClick={() => {
                  window.localStorage.setItem("reims_web_onboarding_done", "1");
                  setShowFirstTimeAuth(false);
                }}
                className="rounded-lg border border-[#292A3A] bg-[#1A1B28] px-3 py-2 text-xs font-medium text-slate-300 hover:bg-[#222436]"
              >
                {t("web.onboarding.skip")}
              </button>
              <button
                type="button"
                disabled={savingFirstTimeAuth || !firstTimePassword}
                onClick={async () => {
                  if (firstTimePassword !== firstTimeConfirm) {
                    addToast("error", t("web.onboarding.password_mismatch"));
                    return;
                  }
                  setSavingFirstTimeAuth(true);
                  try {
                    await api.updateWebAuth(true, firstTimePassword);
                    window.localStorage.setItem("reims_web_onboarding_done", "1");
                    setAuthRequired(true);
                    setShowFirstTimeAuth(false);
                    addToast("success", t("web.onboarding.password_saved"));
                  } catch (err) {
                    addToast(
                      "error",
                      t("web.onboarding.password_error"),
                      err instanceof Error ? err.message : String(err)
                    );
                  } finally {
                    setSavingFirstTimeAuth(false);
                  }
                }}
                className="rounded-lg bg-violet-600 px-3 py-2 text-xs font-medium text-white hover:bg-violet-500 disabled:opacity-50"
              >
                {savingFirstTimeAuth ? t("web.onboarding.saving") : t("web.onboarding.set_password")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
