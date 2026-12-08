"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { TelemetryPanel } from "../../components/telemetry/TelemetryPanel";
import { getCurrentUser } from "../../lib/api/auth";

export default function TelemetryPage() {
  const [userRole, setUserRole] = useState<string | null>(null);

  useEffect(() => {
    getCurrentUser()
      .then((u) => setUserRole(u.role))
      .catch(() => setUserRole(null));
  }, []);

  return (
    <div className="space-y-5 max-w-7xl mx-auto">
      <div className="flex items-center gap-3">
        <Link
          href="/assets"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A]"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          <span>Back to Console</span>
        </Link>
      </div>
      <TelemetryPanel userRole={userRole} />
    </div>
  );
}
