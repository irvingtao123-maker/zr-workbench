// OpenCloud Web 9.2 loads external apps as Module Federation ESM containers.
let shared;
export function init(scope) {
  shared = scope;
}

async function fromHost(name) {
  const module = shared[name]?.["0.0.0"];
  if (!module) throw new Error("OpenCloud host module unavailable: " + name);
  return (await module.get())();
}

export async function get(exposed) {
  if (exposed !== ".") throw new Error("Unknown workbench app export");
  const [web, vue] = await Promise.all([fromHost("@opencloud-eu/web-pkg"), fromHost("vue")]);
  const app = web.defineWebApplication({
    setup() {
      if (window.parent !== window) {
        const users = web.useUserStore();
        const auth = web.useAuthService();
        const origin = window.location.origin;
        let signingOut = false;
        const currentId = () => {
          const id = users.user?.id;
          return !signingOut && typeof id === "string" && id.length ? id : null;
        };
        function report(requestId) {
          window.parent.postMessage({name: "workbench-cloud:identity", userId: currentId(), requestId}, origin);
        }
        vue.watch(currentId, () => report(), {immediate: true, flush: "sync"});
        window.addEventListener("message", async (event) => {
          if (event.origin !== origin || event.source !== window.parent) return;
          const data = event.data;
          if (data?.name === "workbench-cloud:identity-request") {
            if (typeof data.requestId === "string" && data.requestId.length <= 128) report(data.requestId);
          } else if (data?.name === "workbench-cloud:logout" && !signingOut) {
            signingOut = true;
            report();
            try {
              await auth.logoutUser();
            } catch {
              signingOut = false;
              window.parent.postMessage({name: "workbench-cloud:logout-error"}, origin);
            }
          }
        });
      }
      return {appInfo: {id: "workbench-identity", name: "Workbench identity"}};
    }
  });
  return () => ({default: app});
}
