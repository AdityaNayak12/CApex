import AuthScreen from "../components/AuthScreen";
import { useSession } from "../components/session";
import { BASE_URL } from "../utils";

// The CAPEX login markup lives in AuthScreen (it needs the real auth + Google logic). Once the session is
// stored, the route guard in App.tsx sends the user to /app (or /setup when the org has no engagement).
export default function LoginPage() {
  const { login } = useSession();
  return <AuthScreen baseUrl={BASE_URL} onSuccess={login} />;
}
