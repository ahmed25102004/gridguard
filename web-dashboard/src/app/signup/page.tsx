"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Zap,
  UserPlus,
  CheckCircle,
  AlertCircle,
  Shield,
  User,
  Mail,
  Lock,
  Wifi,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import { register } from "@/lib/api/auth";

const SUBSTATIONS = [
  "Cairo North Primary (220kV)",
  "Giza West Bulk Supply (500kV)",
  "Alexandria East Industrial (220kV)",
  "Suez Canal Interconnection (500kV)",
  "Aswan High Dam Grid Node (500kV)",
];

const ROLES = [
  { id: "Technician", label: "Field Technician (Mobile & Dispatch)" },
  { id: "Engineer", label: "Substation AI & Telemetry Engineer" },
];

export default function SignUpPage() {
  const router = useRouter();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [substation, setSubstation] = useState(SUBSTATIONS[0]);
  const [role, setRole] = useState("Engineer");
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const handleSignUp = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);

    if (password.length < 8) {
      setErrorMsg("Password must be at least 8 characters long.");
      setLoading(false);
      return;
    }

    try {
      const user = await register({
        email: email.trim(),
        password,
        full_name: fullName.trim(),
        role_name: role,
      });

      setSuccessMsg(
        `Account created for ${user.email}! Redirecting to Smart Grid Platform...`
      );
      setTimeout(() => {
        router.push("/assets");
      }, 750);
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to sign up. Please try again.";
      setErrorMsg(msg);
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#FFFFFF] sm:bg-[#F4F7FC] text-[#0D1B2A] flex flex-col">
      <div className="relative overflow-hidden bg-gradient-to-b from-[#093170] via-[#0D47A1] to-[#1E88E5] pt-9 pb-22 px-4 text-center text-white">
        <div className="relative z-10 max-w-md mx-auto flex flex-col items-center">
          <div className="inline-flex items-center gap-2 rounded-full bg-white/15 border border-white/20 px-4 py-1.5 text-xs font-medium text-white">
            <Wifi className="w-3.5 h-3.5 text-[#E3F2FD]" />
            <span>Substation Engineering Registration</span>
          </div>

          <div className="mt-5 flex h-14 w-14 items-center justify-center rounded-full bg-white/15 border border-white/20">
            <Zap className="h-7 w-7 fill-current text-white" />
          </div>

          <h1 className="mt-4 text-2xl sm:text-3xl font-extrabold tracking-tight text-white">
            Smart Grid Asset Platform
          </h1>
          <p className="mt-1 text-xs sm:text-sm text-[#E3F2FD]/85">
            Create Authorized Substation Account
          </p>
        </div>
      </div>

      <div className="relative z-20 -mt-12 px-0 sm:px-4 pb-10 flex-1 flex flex-col items-center">
        <div className="w-full max-w-[460px] rounded-t-[28px] sm:rounded-[28px] bg-white sm:border sm:border-[#E6EDF5] px-7 py-9 sm:p-10 sm:shadow-[0_12px_40px_-8px_rgba(13,27,42,0.08)]">
          <div className="text-center">
            <h2 className="text-2xl font-extrabold text-[#0D1B2A] tracking-tight">
              Create Account
            </h2>
            <p className="mt-1.5 text-sm text-[#546E7A]">
              Register to access grid operations
            </p>
          </div>

          {errorMsg && (
            <div className="mt-5 p-3.5 rounded-2xl border border-[#EF9A9A] bg-[#FFEBEE] text-[#C62828] text-xs font-medium flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {successMsg && (
            <div className="mt-5 p-3.5 rounded-2xl border border-[#A5D6A7] bg-[#E8F5E9] text-[#2E7D32] text-xs font-medium flex items-start gap-2">
              <CheckCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{successMsg}</span>
            </div>
          )}

          <form onSubmit={handleSignUp} className="mt-7 space-y-4">
            <div className="relative">
              <User className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Full Name (e.g. Eng. Ahmed Mousa)"
                className="w-full pl-11 pr-4 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0]"
              />
            </div>

            <div className="relative">
              <Mail className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="Work Email Address"
                className="w-full pl-11 pr-4 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0]"
              />
            </div>

            <div className="relative">
              <Lock className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Password (min. 8 characters)"
                className="w-full pl-11 pr-4 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0]"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <select
                value={substation}
                onChange={(e) => setSubstation(e.target.value)}
                aria-label="Assigned Substation Node"
                className="w-full px-3.5 py-3 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] text-xs font-medium focus:outline-none focus:border-[#1565C0]"
              >
                {SUBSTATIONS.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>

              <select
                value={role}
                onChange={(e) => setRole(e.target.value)}
                aria-label="Platform Role"
                className="w-full px-3.5 py-3 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] text-xs font-medium focus:outline-none focus:border-[#1565C0]"
              >
                {ROLES.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full mt-2 inline-flex items-center justify-center gap-2 px-5 py-3.5 rounded-2xl bg-[#1565C0] hover:bg-[#0D47A1] text-white font-bold text-sm shadow-sm transition cursor-pointer disabled:opacity-50"
            >
              {loading ? (
                <span className="size-4 rounded-full border-2 border-white/30 border-t-white animate-spin" />
              ) : (
                <>
                  <UserPlus className="w-4 h-4" />
                  <span>Create Account</span>
                </>
              )}
            </button>
          </form>

          <div className="mt-7 space-y-2 text-center">
            <div className="inline-flex items-center gap-1.5 text-xs text-[#546E7A]">
              <span>BOLA Scoped • Tenant-Isolated Substation Vault</span>
              <Shield className="w-3.5 h-3.5 text-[#1565C0]" />
            </div>
            <p className="text-xs text-[#546E7A]">
              Already have an account?{" "}
              <Link href="/login" className="text-[#1565C0] font-bold hover:text-[#0D47A1]">
                Sign in here
              </Link>
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
