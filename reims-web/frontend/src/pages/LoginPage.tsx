import React, { useState } from "react";
import { KeyRound, Lock } from "lucide-react";
import { Button } from "@/components/ui/Primitives";
import { useI18n } from "@/i18n";
import * as api from "@/services/api";

export function LoginPage({ onSuccess }: { onSuccess: () => void }) {
  const { t } = useI18n();
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [needs2fa, setNeeds2fa] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await api.login(password, needs2fa ? totpCode : undefined);
      if (res.requires_2fa) {
        setNeeds2fa(true);
        return;
      }
      onSuccess();
    } catch (err) {
      if (err instanceof api.ApiError && err.message === "invalid_totp") {
        setError(t("web.login.invalid_totp"));
      } else {
        setError(t("web.login.invalid_password"));
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-[#090A10] p-4">
      <img
        src="/wallpaper.png"
        alt=""
        className="pointer-events-none absolute inset-0 h-full w-full object-cover opacity-30"
      />
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-[#090A10]/60 via-[#090A10]/80 to-[#090A10]" />

      <div className="glass-surface relative z-10 w-full max-w-md rounded-2xl border border-[#292A3A] p-8 shadow-2xl">
        <div className="flex flex-col items-center text-center">
          <img
            src="/logo.png"
            alt="Reims Desktop"
            className="h-16 w-16 rounded-2xl border border-[#292A3A] shadow-[0_0_30px_rgba(139,92,246,0.35)]"
          />
          <h1 className="mt-4 text-xl font-semibold tracking-tight text-white">
            Reims Cloud Console
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            {t("web.login.subtitle")}
          </p>
        </div>

        <form onSubmit={handleSubmit} className="mt-6 space-y-4">
          {!needs2fa ? (
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                {t("web.login.password")}
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-500" />
                <input
                  type="password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••••••"
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10]/80 py-2.5 pr-3 pl-9 text-sm text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                />
              </div>
            </div>
          ) : (
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                {t("web.login.totp_label")}
              </label>
              <div className="relative">
                <KeyRound className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-500" />
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  placeholder="000000"
                  className="w-full rounded-xl border border-[#292A3A] bg-[#090A10]/80 py-2.5 pr-3 pl-9 font-mono text-sm tracking-widest text-white placeholder-slate-500 focus:border-violet-500 focus:outline-none"
                />
              </div>
              <button
                type="button"
                onClick={() => {
                  setNeeds2fa(false);
                  setTotpCode("");
                  setError(null);
                }}
                className="mt-2 text-xs text-slate-400 hover:text-slate-200"
              >
                {t("web.login.back_to_password")}
              </button>
            </div>
          )}

          {error && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
              {error}
            </div>
          )}

          <Button type="submit" variant="primary" className="w-full" loading={loading}>
            {needs2fa ? t("web.login.verify_totp") : t("web.login.submit")}
          </Button>
        </form>
      </div>
    </div>
  );
}
