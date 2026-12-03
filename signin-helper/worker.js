// Layover-Pi sign-in helper (Cloudflare Worker).
//
// Google needs the app's client secret to finish a sign-in, and a secret can't ship in a public download.
// So each Layover Pi sends its sign-in code (or refresh token) here; this adds the secret, which lives only
// in Cloudflare's encrypted settings, and passes the request to Google. Nothing is stored or logged.
// It only talks to Google's token endpoint, only for the two requests Layover makes, and a new sign-in
// must carry the PKCE verifier that only the Pi which started it has.

const GOOGLE_TOKEN = "https://oauth2.googleapis.com/token";
const REDIRECT_URI = "https://fatmosthegreat.github.io/Layover-Pi/oauth.html";

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (pathname !== "/token") return new Response("Layover-Pi sign-in helper\n", { status: 404 });
    if (request.method !== "POST") return new Response("POST only\n", { status: 405 });
    // A Pi asks about once an hour; this stops one address from using up the free daily allowance for everyone.
    const { success } = await env.LIMIT.limit({ key: request.headers.get("cf-connecting-ip") || "unknown" });
    if (!success) return Response.json({ error: "slow_down" }, { status: 429 });

    const form = new URLSearchParams(await request.text());
    const body = new URLSearchParams({ client_id: env.CLIENT_ID, client_secret: env.CLIENT_SECRET });
    const grant = form.get("grant_type");

    if (grant === "authorization_code" && form.get("code") && form.get("code_verifier")) {
      body.set("grant_type", grant);
      body.set("code", form.get("code"));
      body.set("code_verifier", form.get("code_verifier"));
      body.set("redirect_uri", REDIRECT_URI);
    } else if (grant === "refresh_token" && form.get("refresh_token")) {
      body.set("grant_type", grant);
      body.set("refresh_token", form.get("refresh_token"));
    } else {
      return Response.json({ error: "invalid_request" }, { status: 400 });
    }

    const google = await fetch(GOOGLE_TOKEN, { method: "POST", body });
    return new Response(google.body, {
      status: google.status,
      headers: { "content-type": "application/json", "cache-control": "no-store" },
    });
  },
};
