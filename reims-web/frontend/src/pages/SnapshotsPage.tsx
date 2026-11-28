import { useCallback, useEffect, useState } from "react";
import { Archive, Camera, Plus, RotateCcw, Trash2 } from "lucide-react";
import { Button, Card } from "@/components/ui/Primitives";
import * as api from "@/services/api";
import type { VmBackup, VmInfo, VmSnapshot } from "@/types/vm";

export function SnapshotsPage({
  vms,
  onToast,
}: {
  vms: VmInfo[];
  onToast: (kind: "success" | "error" | "info", title: string, desc?: string) => void;
}) {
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
      onToast("error", "Erro ao carregar snapshots/backups", String(e));
    }
  }, [onToast]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const handleCreateSnapshot = async () => {
    if (!vmName || !snapName.trim()) return;
    setBusy(true);
    try {
      const created = await api.createSnapshot(vmName, snapName.trim(), "Snapshot manual");
      setSnapName("");
      await refresh();
      onToast(
        "success",
        `Snapshot "${created.name}" criado`,
        created.method === "qmp"
          ? "Estado salvo a quente via QMP."
          : created.mocked
            ? "Modo simulado ativo."
            : "Snapshot QCOW2 salvo em disco."
      );
    } catch (e) {
      onToast("error", "Falha ao criar snapshot", String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreSnapshot = async (s: VmSnapshot) => {
    setBusy(true);
    try {
      await api.restoreSnapshot(s.vm_name, s.id);
      onToast("success", `Snapshot "${s.name}" restaurado em "${s.vm_name}"`);
    } catch (e) {
      onToast("error", "Falha ao restaurar snapshot", String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteSnapshot = async (s: VmSnapshot) => {
    setBusy(true);
    try {
      await api.deleteSnapshot(s.vm_name, s.id);
      await refresh();
      onToast("success", `Snapshot "${s.name}" removido`);
    } catch (e) {
      onToast("error", "Falha ao remover snapshot", String(e));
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
      onToast("success", `Backup "${created.label}" criado`, `Armazenado em ${created.path}`);
    } catch (e) {
      onToast(
        "error",
        "Falha ao criar backup",
        String(e).includes("vm_must_be_stopped_for_backup")
          ? "Desligue a VM antes de gerar um backup completo do disco."
          : String(e)
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreBackup = async (b: VmBackup) => {
    setBusy(true);
    try {
      await api.restoreBackup(b.vm_name, b.id);
      onToast("success", `Backup "${b.label}" restaurado para "${b.vm_name}"`);
    } catch (e) {
      onToast(
        "error",
        "Falha ao restaurar backup",
        String(e).includes("vm_must_be_stopped_for_backup")
          ? "Desligue a VM antes de restaurar um backup completo."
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
      onToast("success", `Backup "${b.label}" removido`);
    } catch (e) {
      onToast("error", "Falha ao remover backup", String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">Snapshots e Backups</h1>
          <p className="text-xs text-slate-400">
            Snapshots QCOW2/QMP para restauração rápida e backups completos em disco externo.
          </p>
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
            Snapshots ({snapshots.length})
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
            Backups ({backups.length})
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
              {vms.length === 0 && <option value="">Nenhuma VM</option>}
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
              placeholder="Nome do snapshot (ex.: pre-xcode-update)"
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
              Criar Snapshot
            </Button>
          </Card>

          {snapshots.length === 0 ? (
            <Card className="flex flex-col items-center justify-center p-12 text-center">
              <Camera className="h-10 w-10 text-slate-600" />
              <h3 className="mt-3 text-sm font-medium text-white">Nenhum snapshot salvo</h3>
              <p className="mt-1 text-xs text-slate-400">
                Crie um snapshot acima para registrar um ponto de restauração.
              </p>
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
                      {new Date(s.created_at).toLocaleString("pt-BR")} • {s.description}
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
                      Restaurar
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={busy}
                      onClick={() => handleDeleteSnapshot(s)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Remover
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
              {vms.length === 0 && <option value="">Nenhuma VM</option>}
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
              placeholder="Rótulo do backup (ex.: antes-macos-15)"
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
              Gerar Backup
            </Button>
          </Card>

          {backups.length === 0 ? (
            <Card className="flex flex-col items-center justify-center p-12 text-center">
              <Archive className="h-10 w-10 text-slate-600" />
              <h3 className="mt-3 text-sm font-medium text-white">Nenhum backup externo</h3>
              <p className="mt-1 text-xs text-slate-400">
                Desligue uma VM e gere um backup completo do disco e configurações.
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
                      {new Date(b.created_at).toLocaleString("pt-BR")} • {b.path}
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
                      Restaurar
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={busy}
                      onClick={() => handleDeleteBackup(b)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Remover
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
