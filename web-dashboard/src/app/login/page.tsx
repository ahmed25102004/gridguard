"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Shield,
  CheckCircle,
  AlertCircle,
  Mail,
  Lock,
  Eye,
  EyeOff,
  ArrowRight,
  ChevronDown,
  Users,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import { login } from "@/lib/api/auth";
import { AuthBackdropShell } from "@/components/auth/AuthBackdropShell";

const DEMO_ACCOUNTS = [
  {
    role: "Grid Operator",
    email: "operator@gridguard.ai",
    password: "GridOperator2026!",
    tag: "220kV",
    tagStyle: "bg-[#E3F2FD] text-[#0D47A1]",
  },
  {
    role: "AI Lead",
    email: "ai-engineer@gridguard.ai",
    password: "AIEngineer2026!",
    tag: "ML & RAG",
    tagStyle: "bg-[#EDE7F6] text-[#4527A0]",
  },
  {
    role: "Security Lead",
    email: "appsec@gridguard.ai",
    password: "SecurityLead2026!",
    tag: "BOLA",
    tagStyle: "bg-[#E8F5E9] text-[#2E7D32]",
  },
  {
    role: "Field Tech",
    email: "technician@gridguard.ai",
    password: "Technician2026!",
    tag: "Dispatch",
    tagStyle: "bg-[#FFF8E1] text-[#E65100]",
  },
];

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showDemos, setShowDemos] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const handleSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);

    try {
      const user = await login(email.trim(), password);
      setSuccessMsg(
        `Welcome, ${user.full_name || user.email}! Redirecting to Smart Grid Platform...`
      );
      setTimeout(() => {
        router.push("/assets");
      }, 600);
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to sign in. Please try again.";
      setErrorMsg(msg);
      setLoading(false);
    }
  };

  const fillDemo = (acc: (typeof DEMO_ACCOUNTS)[0]) => {
    setEmail(acc.email);
    setPassword(acc.password);
    setErrorMsg(null);
    setShowDemos(false);
  };

  return (
    <AuthBackdropShell
      badgeText="Online — Network Connected"
      heroTitle="Smart Grid Asset Platform"
      heroHighlight="Command Center"
      heroSubtitle="Monitor high-voltage substations, inspect SCADA anomalies, and consult grounded ABB & Siemens OEM manuals with role-isolated security."
    >
      <div className="text-center">
        <h2 className="text-2xl font-extrabold text-[#0D1B2A] tracking-tight">
          Welcome Back
        </h2>
        <p className="mt-1.5 text-sm text-[#546E7A]">
          Sign in to your substation operator account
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

      <form onSubmit={handleSignIn} className="mt-6 space-y-4">
        <div className="relative">
          <Mail className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Technician Email"
            className="w-full pl-11 pr-4 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0] transition"
          />
        </div>

        <div className="relative">
          <Lock className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type={showPassword ? "text" : "password"}
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Password"
            className="w-full pl-11 pr-11 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0] transition"
          />
          <button
            type="button"
            onClick={() => setShowPassword((prev) => !prev)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            className="absolute right-4 top-1/2 -translate-y-1/2 text-[#546E7A] hover:text-[#1565C0] p-1 cursor-pointer"
          >
            {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
          </button>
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
              <ArrowRight className="w-4 h-4" />
              <span>Authenticate</span>
            </>
          )}
        </button>
      </form>

      <div className="my-5 flex items-center gap-3">
        <div className="h-px flex-1 bg-[#E6EDF5]" />
        <span className="text-xs font-semibold text-[#78909C]">OR</span>
        <div className="h-px flex-1 bg-[#E6EDF5]" />
      </div>

      <button
        type="button"
        onClick={() => setShowDemos((prev) => !prev)}
        className="w-full inline-flex items-center justify-center gap-2 px-5 py-3 rounded-2xl border border-[#D0DCE8] bg-white hover:bg-[#F4F7FC] hover:border-[#1565C0] text-[#0D1B2A] font-bold text-xs transition cursor-pointer"
      >
        <Users className="w-4 h-4 text-[#1565C0]" />
        <span>Quick Demo Accounts</span>
        <ChevronDown
          className={`w-4 h-4 text-[#546E7A] transition-transform ${
            showDemos ? "rotate-180" : ""
          }`}
        />
      </button>

      {showDemos && (
        <div className="mt-3 grid grid-cols-2 gap-2">
          {DEMO_ACCOUNTS.map((a) => (
            <button
              key={a.email}
              type="button"
              onClick={() => fillDemo(a)}
              className="p-2.5 rounded-2xl border border-[#E6EDF5] bg-[#F4F7FC] hover:bg-[#E3F2FD] hover:border-[#1565C0] text-left transition cursor-pointer"
            >
              <div className="flex items-center justify-between gap-1">
                <span className="text-xs font-bold text-[#0D1B2A] truncate">
                  {a.role}
                </span>
                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded-md ${a.tagStyle}`}>
                  {a.tag}
                </span>
              </div>
              <p className="text-[10px] text-[#546E7A] font-mono truncate mt-0.5">
                {a.email}
              </p>
            </button>
          ))}
        </div>
      )}

      <div className="mt-7 space-y-2 text-center">
        <div className="inline-flex items-center gap-1.5 text-xs text-[#546E7A]">
          <span>Secure • Role-Scoped JWT &amp; AES-256 Vault</span>
          <Shield className="w-3.5 h-3.5 text-[#1565C0]" />
        </div>
        <p className="text-xs text-[#546E7A]">
          New to the substation?{" "}
          <Link href="/signup" className="text-[#1565C0] font-bold hover:text-[#0D47A1]">
            Create Account
          </Link>
        </p>
      </div>
    </AuthBackdropShell>
  );
}
