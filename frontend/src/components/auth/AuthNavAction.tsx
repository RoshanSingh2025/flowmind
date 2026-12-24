"use client";

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { getStoredUser, type AuthUser } from "@/lib/auth";
import { authApi } from "@/lib/api";

export function AuthNavAction() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [isSigningOut, setIsSigningOut] = useState(false);

  useEffect(() => {
    setCurrentUser(getStoredUser());
  }, []);

  if (!currentUser) {
    return (
      <Button asChild variant="outline" size="sm">
        <Link href="/login">Sign in</Link>
      </Button>
    );
  }

  return (
    <Button
      variant="outline"
      size="sm"
      disabled={isSigningOut}
      onClick={async () => {
        setIsSigningOut(true);
        try {
          await queryClient.cancelQueries();
          await authApi.logout();
          setCurrentUser(null);
          router.replace("/login");
          queryClient.clear();
        } finally {
          setIsSigningOut(false);
        }
      }}
    >
      Sign out
      <span className="hidden sm:inline"> ({currentUser.username})</span>
    </Button>
  );
}
