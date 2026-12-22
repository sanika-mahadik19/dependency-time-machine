"use client";

import { useEffect, useState } from "react";
import Image from "next/image";
import { LogOut, Moon, RefreshCw, Shield, Sun } from "lucide-react";
import { useAuth, useTheme, useToast } from "@/components/providers";
import { dtmApi } from "@/lib/api-client";

export default function SettingsPage() {
  const { user, setAuthenticatedUser, refreshUser, logout } = useAuth();
  const { theme, setTheme } = useTheme();
  const { showToast } = useToast();

  const [editingProfile, setEditingProfile] = useState(false);
  const [fullName, setFullName] = useState(user?.full_name || "");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [savingPassword, setSavingPassword] = useState(false);
  const [refreshingProfile, setRefreshingProfile] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!editingProfile && user?.full_name) {
      setFullName(user.full_name);
    }
  }, [editingProfile, user?.full_name]);

  const handleRefreshProfile = async () => {
    setError(null);
    setRefreshingProfile(true);
    try {
      const fresh = await refreshUser();
      if (fresh) {
        setFullName(fresh.full_name);
        showToast("Profile refreshed", "info", `Synced account for ${fresh.email}.`);
      }
    } finally {
      setRefreshingProfile(false);
    }
  };

  const handleSaveName = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!fullName.trim()) {
      setError("Display name cannot be blank.");
      return;
    }
    setError(null);
    setSavingProfile(true);
    try {
      const updated = await dtmApi.updateMe({ full_name: fullName.trim() });
      setAuthenticatedUser(updated);
      setEditingProfile(false);
      showToast("Profile updated", "success", `Saved display name "${updated.full_name}".`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update profile";
      setError(msg);
      showToast("Update failed", "error", msg);
    } finally {
      setSavingProfile(false);
    }
  };

  const handleCancelEdit = () => {
    setFullName(user?.full_name || "");
    setEditingProfile(false);
    setError(null);
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (
      newPassword.length < 8 ||
      !/[A-Za-z]/.test(newPassword) ||
      !/[^A-Za-z\s]/.test(newPassword)
    ) {
      const msg =
        "New password must be at least 8 characters and include a letter plus a number or symbol.";
      setError(msg);
      return;
    }
    setSavingPassword(true);
    try {
      await dtmApi.updateMe({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      showToast("Password updated", "success", "Other active sessions have been revoked.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to change password";
      setError(msg);
      showToast("Password update failed", "error", msg);
    } finally {
      setSavingPassword(false);
    }
  };

  const initials =
    (user?.full_name || "U")
      .split(" ")
      .filter(Boolean)
      .slice(0, 2)
      .map((p) => p[0]?.toUpperCase())
      .join("") || "U";

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">
            Profile &amp; Workspace Settings
          </h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Manage your authenticated reviewer profile, display theme, and security posture.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleRefreshProfile()}
          disabled={refreshingProfile}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshingProfile ? "animate-spin" : ""}`} />
          Refresh Profile
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-500"
        >
          {error}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Profile Information Card — NEVER displays password */}
        <section className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center gap-4">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-sky-500 to-indigo-600 text-lg font-bold text-white shadow">
              {initials}
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="truncate text-lg font-bold text-slate-900 dark:text-white">
                  {user?.full_name}
                </h2>
                <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold uppercase text-emerald-500">
                  Active
                </span>
              </div>
              <div className="truncate text-sm text-slate-500 dark:text-slate-400">
                {user?.email}
              </div>
            </div>
          </div>

          <dl className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-950/60 sm:grid-cols-2">
            <div>
              <dt className="text-slate-500">Account Identifier</dt>
              <dd className="mt-0.5 font-mono text-slate-800 dark:text-slate-200">
                {user?.id ? `${user.id.slice(0, 8)}…${user.id.slice(-4)}` : "—"}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Assigned Role</dt>
              <dd className="mt-0.5 font-semibold uppercase text-sky-500">{user?.role || "—"}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Member Since</dt>
              <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                {user?.created_at ? new Date(user.created_at).toLocaleDateString() : "—"}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Email Verification Note</dt>
              <dd className="mt-0.5 text-slate-500">
                Primary sign-in identifier (email changes disabled without SMTP verification)
              </dd>
            </div>
          </dl>

          {editingProfile ? (
            <form onSubmit={handleSaveName} className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-500">
                  Display Name
                </label>
                <input
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={handleCancelEdit}
                  className="rounded-xl border border-slate-300 px-4 py-2 text-xs font-medium text-slate-700 dark:border-slate-700 dark:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingProfile}
                  className="rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
                >
                  {savingProfile ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          ) : (
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => {
                  setFullName(user?.full_name || "");
                  setEditingProfile(true);
                }}
                className="rounded-xl border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
              >
                Edit Display Name
              </button>
            </div>
          )}
        </section>

        {/* Password Rotation & Session Control */}
        <form
          onSubmit={handleChangePassword}
          className="flex flex-col justify-between space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
        >
          <div className="space-y-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Account Security &amp; Password Update
              </h2>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Passwords are stored with salted scrypt hashes and backed by HttpOnly session cookies.
                Updating your password automatically revokes other active sessions.
              </p>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">
                Current Password
              </label>
              <input
                type="password"
                required
                autoComplete="current-password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500">
                New Password (min 8 characters, letter + number/symbol)
              </label>
              <input
                type="password"
                required
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-4 dark:border-slate-800">
            <button
              type="button"
              onClick={() => void logout()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/40 px-3.5 py-2 text-xs font-semibold text-rose-500 hover:bg-rose-500/10"
            >
              <LogOut className="h-3.5 w-3.5" /> Sign out of workspace
            </button>
            <button
              type="submit"
              disabled={savingPassword}
              className="rounded-xl bg-indigo-500 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-400 disabled:opacity-50"
            >
              {savingPassword ? "Updating..." : "Update Password"}
            </button>
          </div>
        </form>
      </div>

      {/* Appearance & Sandbox Architecture */}
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            Appearance &amp; Display Theme
          </h2>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Switch between high-contrast dark mode and crisp daylight developer mode. Preference is
            saved in your browser.
          </p>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={() => setTheme("dark")}
              className={`inline-flex items-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-medium ${
                theme === "dark"
                  ? "border-sky-500 bg-sky-500/15 text-sky-400"
                  : "border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-300"
              }`}
            >
              <Moon className="h-4 w-4" /> Dark Theme
            </button>
            <button
              type="button"
              onClick={() => setTheme("light")}
              className={`inline-flex items-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-medium ${
                theme === "light"
                  ? "border-sky-500 bg-sky-500/15 text-sky-600"
                  : "border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-300"
              }`}
            >
              <Sun className="h-4 w-4" /> Light Theme
            </button>
          </div>
        </div>

        <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center gap-2">
            <Shield className="h-5 w-5 text-emerald-500" />
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Sandbox &amp; Isolation Posture
            </h2>
          </div>
          <Image
            src="/images/sandbox-isolation.svg"
            alt="Sandbox two-phase install proxy and offline test execution isolation"
            width={420}
            height={200}
            unoptimized
            className="w-full rounded-xl border border-slate-800/40"
          />
        </div>
      </div>
    </div>
  );
}
