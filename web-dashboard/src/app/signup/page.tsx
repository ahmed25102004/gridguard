"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  UserPlus,
  CheckCircle,
  AlertCircle,
  User,
  Mail,
  Lock,
  Eye,
  EyeOff,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import { register } from "@/lib/api/auth";
import { AuthBackdropShell } from "@/components/auth/AuthBackdropShell";

const ROLES = [
  { id: "Admin", label: "Admin" },
  { id: "Engineer", label: "Engineer" },
  { id: "Technician", label: "Technical" },
] as const;

export default function SignUpPage() {
  const router = useRouter();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [role, setRole] = useState<string>("Engineer");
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
    <AuthBackdropShell
      badgeText="Substation Engineering Registration"
      heroTitle="Create Your"
      heroHighlight="GridGuard Account"
      heroSubtitle="Join the substation intelligence portal with private AI Assistant chat threads, live GIS telemetry, and assigned field operations."
    >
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

      <form onSubmit={handleSignUp} className="mt-6 space-y-4">
        <div className="relative">
          <User className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            required
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            placeholder="Full Name (e.g. Eng. Ahmed Mousa)"
            aria-label="Full Name"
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
            placeholder="Email Address"
            aria-label="Email Address"
            className="w-full pl-11 pr-4 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0]"
          />
        </div>

        <div className="relative">
          <Lock className="w-4 h-4 text-[#546E7A] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type={showPassword ? "text" : "password"}
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Password (min. 8 characters)"
            aria-label="Password"
            className="w-full pl-11 pr-11 py-3.5 rounded-2xl border border-[#D0DCE8] bg-white text-[#0D1B2A] placeholder-[#78909C] text-sm focus:outline-none focus:ring-2 focus:ring-[#1565C0]/20 focus:border-[#1565C0]"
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

        {/* Clean 3-Option Role Selector */}
        <div className="space-y-2 pt-1">
          <span className="block text-xs font-bold text-[#546E7A] px-1">
            Role
          </span>
          <div
            role="radiogroup"
            aria-label="Account Role"
            className="grid grid-cols-3 gap-2"
          >
            {ROLES.map((r) => {
              const selected = role === r.id;
              return (
                <button
                  key={r.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => setRole(r.id)}
                  className={`py-2.5 px-3 rounded-2xl text-xs font-bold border transition cursor-pointer ${
                    selected
                      ? "bg-[#1565C0] border-[#1565C0] text-white shadow-sm"
                      : "bg-white border-[#D0DCE8] text-[#0D1B2A] hover:border-[#1565C0] hover:bg-[#F4F7FC]"
                  }`}
                >
                  {r.label}
                </button>
              );
            })}
          </div>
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

      <p className="mt-6 text-center text-xs text-[#546E7A]">
        Already have an account?{" "}
        <Link href="/login" className="text-[#1565C0] font-bold hover:text-[#0D47A1]">
          Sign in here
        </Link>
      </p>
    </AuthBackdropShell>
  );
}
