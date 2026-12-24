export function isTrustedOrigin(origin: string | null, appOrigin: string | undefined) {
  if (!origin || !appOrigin) {
    return false;
  }

  try {
    const requestOrigin = new URL(origin);
    const trustedOrigin = new URL(appOrigin);
    const localHosts = new Set(["localhost", "127.0.0.1"]);
    const isLocalhostAlias =
      process.env.NODE_ENV !== "production" &&
      requestOrigin.hostname !== trustedOrigin.hostname &&
      localHosts.has(requestOrigin.hostname) &&
      localHosts.has(trustedOrigin.hostname) &&
      requestOrigin.protocol === trustedOrigin.protocol &&
      requestOrigin.port === trustedOrigin.port;

    return (
      requestOrigin.origin === origin &&
      trustedOrigin.origin === appOrigin.replace(/\/+$/, "") &&
      (requestOrigin.origin === trustedOrigin.origin || isLocalhostAlias)
    );
  } catch {
    return false;
  }
}
