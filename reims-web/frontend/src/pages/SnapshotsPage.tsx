import { useCallback, useEffect, useState } from "react";
import { Archive, Camera, Plus, RotateCcw, Trash2 } from "lucide-react";
import { Button, Card } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import * as api from "@/services/api";
import type { VmBackup, VmInfo, VmSnapshot } from "@/types/vm";

export function SnapshotsPage({
  vms,
  onToast,
}: {
  vms: VmInfo[];
  onToast: (kind: "success" | "error" | "info", title: string, desc?: string) => void;
}) {
  const { t, locale } = useI18n();
  const [tab, setTab] = useState<"snapshots" | "backups">("snapshots");
  const [snapshots, setSnapshots] = useState<VmSnapshot[]>([]);
  const [backups, setBackups] = useState<VmBackup[]>([]);
  const [vmName, setVmName] = useState(vms[0]?.name || "");
  const [snapName, setSnapName] = useState("");
  const [backupLabel, setBackupLabel] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!vmName && vms[0]?.name) {
      setVmName(vms[0].name);
    }
  }, [vms, vmName]);

  const refresh = useCallback(async () => {
    try {
      const [snaps, bkps] = await Promise.all([api.listSnapshots(), api.listBackups()]);
      setSnapshots(snaps);
      setBackups(bkps);
    } catch (e) {
      onToast("error", t("web.snapshots.load_error_title"), String(e));
    }
  }, [onToast, t]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const handleCreateSnapshot = async () => {
    if (!vmName || !snapName.trim()) return;
    setBusy(true);
    try {
      const created = await api.createSnapshot(
        vmName,
        snapName.trim(),
        t("web.snapshots.default_description")
      );
      setSnapName("");
      await refresh();
      onToast(
        "success",
        t("web.snapshots.created_title", { name: created.name }),
        created.method === "qmp"
          ? t("web.snapshots.created_qmp")
          : created.mocked
            ? t("web.snapshots.created_mocked")
            : t("web.snapshots.created_qcow2")
      );
    } catch (e) {
      onToast("error", t("web.snapshots.create_failed"), String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreSnapshot = async (s: VmSnapshot) => {
    if (
      !window.confirm(
        t("web.snapshots.restore_confirm", { snapshot: s.name, vm: s.vm_name })
      )
    ) {
      return;
    }
    setBusy(true);
    try {
      await api.restoreSnapshot(s.vm_name, s.id);
      await refresh();
      onToast(
        "success",
        t("web.snapshots.restored_title", { name: s.name, vm: s.vm_name })
      );
    } catch (e) {
      onToast("error", t("web.snapshots.restore_failed"), String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteSnapshot = async (s: VmSnapshot) => {
    setBusy(true);
    try {
      await api.deleteSnapshot(s.vm_name, s.id);
      await refresh();
      onToast("success", t("web.snapshots.removed_title", { name: s.name }));
    } catch (e) {
      onToast("error", t("web.snapshots.remove_failed"), String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateBackup = async () => {
    if (!vmName) return;
    setBusy(true);
    try {
      const created = await api.createBackup(
        vmName,
        backupLabel.trim() || `backup-${new Date().toISOString().slice(0, 10)}`
      );
      setBackupLabel("");
      await refresh();
      onToast(
        "success",
        t("web.snapshots.backup_created_title", { label: created.label }),
        t("web.snapshots.backup_created_desc", { path: created.path })
      );
    } catch (e) {
      onToast(
        "error",
        t("web.snapshots.backup_create_failed"),
        String(e).includes("vm_must_be_stopped_for_backup")
          ? t("web.snapshots.backup_stopped_hint")
          : String(e)
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreBackup = async (b: VmBackup) => {
    if (
      !window.confirm(
        t("web.snapshots.backup_restore_confirm", { backup: b.label, vm: b.vm_name })
      )
    ) {
      return;
    }
    setBusy(true);
    try {
      await api.restoreBackup(b.vm_name, b.id);
      await refresh();
      onToast(
        "success",
        t("web.snapshots.backup_restored_title", { label: b.label, vm: b.vm_name })
      );
    } catch (e) {
      onToast(
        "error",
        t("web.snapshots.backup_restore_failed"),
        String(e).includes("vm_must_be_stopped_for_backup")
          ? t("web.snapshots.backup_restore_stopped_hint")
          : String(e)
      );
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteBackup = async (b: VmBackup) => {
    setBusy(true);
    try {
      await api.deleteBackup(b.vm_name, b.id);
      await refresh();
      onToast("success", t("web.snapshots.backup_removed_title", { label: b.label }));
    } catch (e) {
      onToast("error", t("web.snapshots.backup_remove_failed"), String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">{t("web.snapshots.title")}</h1>
          <p className="text-xs text-slate-400">{t("web.snapshots.subtitle")}</p>
        </div>

        <div className="flex rounded-lg border border-[#292A3A] bg-[#090A10] p-1 text-xs">
          <button
            type="button"
            onClick={() => setTab("snapshots")}
            className={`rounded-md px-3 py-1.5 font-medium transition ${
              tab === "snapshots"
                ? "bg-violet-600 text-white"
                : "text-slate-400 hover:text-white"
            }`}
          >
            {t("web.snapshots.tab_snapshots", { count: snapshots.length })}
          </button>
          <button
            type="button"
            onClick={() => setTab("backups")}
            className={`rounded-md px-3 py-1.5 font-medium transition ${
              tab === "backups"
                ? "bg-violet-600 text-white"
                : "text-slate-400 hover:text-white"
            }`}
          >
            {t("web.snapshots.tab_backups", { count: backups.length })}
          </button>
        </div>
      </div>

      {tab === "snapshots" ? (
        <>
          <Card className="flex flex-wrap items-center gap-3 p-4">
            <select
              value={vmName}
              onChange={(e) => setVmName(e.target.value)}
              className="rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
            >
              {vms.length === 0 && <option value="">{t("web.snapshots.no_vms")}</option>}
              {vms.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name} ({v.status})
                </option>
              ))}
            </select>
            <input
              type="text"
              value={snapName}
              onChange={(e) => setSnapName(e.target.value)}
              placeholder={t("web.snapshots.name_placeholder")}
              className="flex-1 min-w-[200px] rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
            />
            <Button
              variant="primary"
              size="sm"
              loading={busy}
              onClick={handleCreateSnapshot}
              disabled={!vmName || !snapName.trim() || busy}
            >
              <Plus className="h-3.5 w-3.5" />
              {t("web.snapshots.create")}
            </Button>
          </Card>

          {snapshots.length === 0 ? (
            <Card className="flex flex-col items-center justify-center p-12 text-center">
              <Camera className="h-10 w-10 text-slate-600" />
              <h3 className="mt-3 text-sm font-medium text-white">
                {t("web.snapshots.empty_title")}
              </h3>
              <p className="mt-1 text-xs text-slate-400">{t("web.snapshots.empty_desc")}</p>
            </Card>
          ) : (
            <div className="space-y-2.5">
              {snapshots.map((s) => (
                <Card key={`${s.vm_name}-${s.id}`} className="flex items-center justify-between p-4 text-xs">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-white">{s.name}</span>
                      <span className="rounded bg-violet-500/15 px-2 py-0.5 text-[11px] text-violet-300">
                        {s.vm_name}
                      </span>
                      {s.method && (
                        <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                          {s.method}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 text-slate-400">
                      {new Date(s.created_at).toLocaleString(locale)} • {s.description}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => handleRestoreSnapshot(s)}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      {t("web.snapshots.restore")}
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={busy}
                      onClick={() => handleDeleteSnapshot(s)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      {t("web.common.remove")}
                    </Button>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </>
      ) : (
        <>
          <Card className="flex flex-wrap items-center gap-3 p-4">
            <select
              value={vmName}
              onChange={(e) => setVmName(e.target.value)}
              className="rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
            >
              {vms.length === 0 && <option value="">{t("web.snapshots.no_vms")}</option>}
              {vms.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name} ({v.status})
                </option>
              ))}
            </select>
            <input
              type="text"
              value={backupLabel}
              onChange={(e) => setBackupLabel(e.target.value)}
              placeholder={t("web.snapshots.backup_label_placeholder")}
              className="flex-1 min-w-[200px] rounded-lg border border-[#292A3A] bg-[#090A10] px-3 py-2 text-xs text-white"
            />
            <Button
              variant="primary"
              size="sm"
              loading={busy}
              onClick={handleCreateBackup}
              disabled={!vmName || busy}
            >
              <Plus className="h-3.5 w-3.5" />
              {t("web.snapshots.generate_backup")}
            </Button>
          </Card>

          {backups.length === 0 ? (
            <Card className="flex flex-col items-center justify-center p-12 text-center">
              <Archive className="h-10 w-10 text-slate-600" />
              <h3 className="mt-3 text-sm font-medium text-white">
                {t("web.snapshots.backups_empty_title")}
              </h3>
              <p className="mt-1 text-xs text-slate-400">
                {t("web.snapshots.backups_empty_desc")}
              </p>
            </Card>
          ) : (
            <div className="space-y-2.5">
              {backups.map((b) => (
                <Card key={`${b.vm_name}-${b.id}`} className="flex items-center justify-between p-4 text-xs">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-white">{b.label}</span>
                      <span className="rounded bg-violet-500/15 px-2 py-0.5 text-[11px] text-violet-300">
                        {b.vm_name}
                      </span>
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                        {b.size_gb} GB
                      </span>
                    </div>
                    <div className="mt-1 text-slate-400">
                      {new Date(b.created_at).toLocaleString(locale)} • {b.path}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => handleRestoreBackup(b)}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      {t("web.snapshots.restore")}
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={busy}
                      onClick={() => handleDeleteBackup(b)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      {t("web.common.remove")}
                    </Button>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
