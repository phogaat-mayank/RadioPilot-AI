"use client";

import { FormEvent, useEffect, useState } from "react";
import { KeyRound, LogOut, Shield, Trash2, UserCheck, UserPlus, Users, X } from "lucide-react";
import GlassSelect from "./GlassSelect";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export type AuthUser = {
  id: number;
  email: string;
  role: string;
  is_active: boolean;
  created_at?: string | null;
};

type Props = {
  token: string;
  user: AuthUser;
  onClose: () => void;
  onSignOut: () => void;
};

const ROLES = ["rj", "producer", "viewer", "guest", "admin"] as const;

export default function AccountModal({ token, user, onClose, onSignOut }: Props) {
  const isAdmin = user.role.toLowerCase() === "admin";
  const [tab, setTab] = useState<"profile" | "users">("profile");

  // Change password state
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmNewPassword, setConfirmNewPassword] = useState("");
  const [savingPassword, setSavingPassword] = useState(false);

  // Admin user management state
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [loadingUsers, setLoadingUsers] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [newUserPassword, setNewUserPassword] = useState("");
  const [newRole, setNewRole] = useState<string>("rj");
  const [creatingUser, setCreatingUser] = useState(false);

  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const fetchUsers = async () => {
    if (!isAdmin) return;
    setLoadingUsers(true);
    try {
      const res = await fetch(`${API}/auth/users`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(data?.detail || "Could not load accounts");
      setUsers(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load accounts");
    } finally {
      setLoadingUsers(false);
    }
  };

  useEffect(() => {
    if (isAdmin && tab === "users") {
      void fetchUsers();
    }
  }, [isAdmin, tab]);

  const handlePasswordChange = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setNotice("");
    if (newPassword.length < 8) {
      setError("New password must be at least 8 characters.");
      return;
    }
    if (newPassword !== confirmNewPassword) {
      setError("New passwords do not match.");
      return;
    }
    setSavingPassword(true);
    try {
      const res = await fetch(`${API}/auth/change-password`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not update password");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmNewPassword("");
      setNotice("Password updated cleanly.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Password update failed");
    } finally {
      setSavingPassword(false);
    }
  };

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setNotice("");
    if (newUserPassword.length < 8) {
      setError("Initial password must be at least 8 characters.");
      return;
    }
    setCreatingUser(true);
    try {
      const res = await fetch(`${API}/auth/users`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          email: newEmail.trim(),
          password: newUserPassword,
          role: newRole,
          is_active: true,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not create account");
      setNewEmail("");
      setNewUserPassword("");
      setNewRole("rj");
      setNotice(`Account created for ${data.email}.`);
      await fetchUsers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create account");
    } finally {
      setCreatingUser(false);
    }
  };

  const handleUpdateUser = async (target: AuthUser, patch: { role?: string; is_active?: boolean }) => {
    setError("");
    setNotice("");
    try {
      const res = await fetch(`${API}/auth/users/${target.id}`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Update failed");
      setUsers((prev) => prev.map((u) => (u.id === target.id ? data : u)));
      setNotice(`Updated ${target.email}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    }
  };

  const handleDeleteUser = async (target: AuthUser) => {
    if (!window.confirm(`Delete account ${target.email}?`)) return;
    setError("");
    setNotice("");
    try {
      const res = await fetch(`${API}/auth/users/${target.id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data?.detail || "Delete failed");
      }
      setUsers((prev) => prev.filter((u) => u.id !== target.id));
      setNotice(`Removed ${target.email}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-slate-950/75 p-4 backdrop-blur-md"
      role="dialog"
      aria-modal="true"
      aria-label="Account Settings"
    >
      <div className="panel w-full max-w-2xl overflow-hidden p-6">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
          <div className="flex items-center gap-3">
            <div className="grid h-10 w-10 place-items-center rounded-2xl bg-[#00CEC8] text-[#032023]">
              <UserCheck size={20} />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-base font-bold text-white">{user.email}</h2>
                <span className="badge-turquoise px-2 py-0.5 text-[10px] uppercase">{user.role}</span>
              </div>
              <p className="text-xs text-slate-400">Account & Station Access</p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="glass-subcard grid h-9 w-9 place-items-center text-slate-300 hover:text-white"
            aria-label="Close account modal"
          >
            <X size={16} />
          </button>
        </div>

        {/* Navigation Pills */}
        <div className="mt-4 flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setTab("profile");
              setError("");
              setNotice("");
            }}
            className={`glass-capsule-btn flex items-center gap-1.5 px-3 py-1.5 text-xs ${
              tab === "profile" ? "glass-capsule-btn-active" : ""
            }`}
          >
            <KeyRound size={13} /> My Account
          </button>
          {isAdmin && (
            <button
              type="button"
              onClick={() => {
                setTab("users");
                setError("");
                setNotice("");
              }}
              className={`glass-capsule-btn flex items-center gap-1.5 px-3 py-1.5 text-xs ${
                tab === "users" ? "glass-capsule-btn-active" : ""
              }`}
            >
              <Users size={13} /> Team Accounts
            </button>
          )}
        </div>

        {notice && (
          <p className="mt-4 rounded-xl border border-[#00CEC8]/35 bg-[#00CEC8]/10 px-3.5 py-2 text-xs text-[#00CEC8]">
            {notice}
          </p>
        )}
        {error && (
          <p className="mt-4 rounded-xl border border-rose-500/35 bg-rose-500/15 px-3.5 py-2 text-xs text-rose-300">
            {error}
          </p>
        )}

        {tab === "profile" ? (
          <div className="mt-5 space-y-5">
            <form onSubmit={handlePasswordChange} className="glass-subcard space-y-3 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                <Shield size={14} className="text-[#00CEC8]" />
                <span>Change Password</span>
              </div>
              <div className="grid gap-3 md:grid-cols-3">
                <input
                  type="password"
                  required
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="Current password"
                  className="glass-input px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                <input
                  type="password"
                  required
                  minLength={8}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="New password (min 8)"
                  className="glass-input px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                <input
                  type="password"
                  required
                  minLength={8}
                  value={confirmNewPassword}
                  onChange={(e) => setConfirmNewPassword(e.target.value)}
                  placeholder="Confirm new password"
                  className="glass-input px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
              </div>
              <div className="flex items-center justify-between pt-1">
                <button
                  type="button"
                  onClick={onSignOut}
                  className="flex items-center gap-1.5 rounded-xl border border-rose-500/35 bg-rose-500/15 px-3.5 py-2 text-xs font-semibold text-rose-300 hover:bg-rose-500/25 transition"
                >
                  <LogOut size={13} /> Sign Out
                </button>
                <button
                  type="submit"
                  disabled={savingPassword}
                  className="rounded-xl bg-[#00CEC8] px-4 py-2 text-xs font-bold text-[#032023] hover:bg-[#00b5af] transition disabled:opacity-50"
                >
                  {savingPassword ? "Updating..." : "Update Password"}
                </button>
              </div>
            </form>
          </div>
        ) : (
          <div className="mt-5 space-y-4">
            <form onSubmit={handleCreateUser} className="glass-subcard space-y-3 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                <UserPlus size={14} className="text-[#00CEC8]" />
                <span>Add User Account</span>
              </div>
              <div className="grid gap-2.5 md:grid-cols-[1.4fr_1fr_0.8fr_auto]">
                <input
                  type="email"
                  required
                  value={newEmail}
                  onChange={(e) => setNewEmail(e.target.value)}
                  placeholder="user@radiopilot.local"
                  className="glass-input px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                <input
                  type="password"
                  required
                  minLength={8}
                  value={newUserPassword}
                  onChange={(e) => setNewUserPassword(e.target.value)}
                  placeholder="Password (min 8)"
                  className="glass-input px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                <GlassSelect<string>
                  value={newRole}
                  onChange={setNewRole}
                  size="sm"
                  searchable={false}
                  menuMinWidth={128}
                  ariaLabel="New user role"
                  options={ROLES.map((r) => ({ value: r, label: r.toUpperCase() }))}
                />
                <button
                  type="submit"
                  disabled={creatingUser}
                  className="rounded-xl bg-[#00CEC8] px-4 py-2 text-xs font-bold text-[#032023] hover:bg-[#00b5af] transition disabled:opacity-50"
                >
                  {creatingUser ? "Adding..." : "Add"}
                </button>
              </div>
            </form>

            <div className="max-h-64 space-y-2 overflow-y-auto pr-1">
              {loadingUsers ? (
                <p className="py-4 text-center text-xs text-slate-400">Loading accounts...</p>
              ) : (
                users.map((u) => {
                  const isSelf = u.id === user.id;
                  return (
                    <div
                      key={u.id}
                      className="glass-subcard flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate font-semibold text-white">{u.email}</span>
                          {isSelf && <span className="badge-turquoise px-1.5 py-0.5 text-[10px]">You</span>}
                        </div>
                        <span className="text-[11px] text-slate-400">
                          Status: {u.is_active ? "Active" : "Disabled"}
                        </span>
                      </div>

                      <div className="flex items-center gap-2">
                        <div className="w-[112px]">
                          <GlassSelect<string>
                            value={u.role}
                            disabled={isSelf}
                            onChange={(val) => void handleUpdateUser(u, { role: val })}
                            size="sm"
                            searchable={false}
                            menuMinWidth={124}
                            ariaLabel={`Role for ${u.email}`}
                            options={ROLES.map((r) => ({ value: r, label: r.toUpperCase() }))}
                          />
                        </div>

                        <button
                          type="button"
                          disabled={isSelf}
                          onClick={() => void handleUpdateUser(u, { is_active: !u.is_active })}
                          className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition disabled:opacity-40 ${
                            u.is_active
                              ? "border border-[#00CEC8]/35 bg-[#00CEC8]/15 text-[#00CEC8] hover:bg-[#00CEC8]/25"
                              : "border border-amber-500/35 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                          }`}
                        >
                          {u.is_active ? "Active" : "Disabled"}
                        </button>

                        <button
                          type="button"
                          disabled={isSelf}
                          onClick={() => void handleDeleteUser(u)}
                          className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300 transition disabled:opacity-30"
                          title={isSelf ? "Cannot delete your own account" : `Delete ${u.email}`}
                          aria-label={`Delete ${u.email}`}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
