const OWNER = "Nahkamies";
const REPO = "Nahkanews";
const WORKFLOW_FILE = "pages.yml";
const REF = "main";

async function dispatchWorkflow(env) {
  const token = env.GITHUB_TRIGGER_TOKEN;
  if (!token) {
    throw new Error("GITHUB_TRIGGER_TOKEN puuttuu Workerin salaisuuksista.");
  }

  const url =
    `https://api.github.com/repos/${OWNER}/${REPO}` +
    `/actions/workflows/${WORKFLOW_FILE}/dispatches`;
  let lastError = "";

  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "Nahkanews-hourly-trigger/1.0",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ ref: REF }),
      });
      if (response.ok) {
        console.log(`Nahkanews workflow dispatched (HTTP ${response.status}).`);
        return;
      }
      const body = await response.text();
      lastError = `GitHub API HTTP ${response.status}: ${body.slice(0, 300)}`;
      if (response.status !== 429 && response.status < 500) {
        break;
      }
    } catch (error) {
      lastError = `GitHub API -yhteysvirhe: ${String(error)}`;
    }
    if (attempt < 3) {
      await new Promise((resolve) => setTimeout(resolve, attempt === 1 ? 2000 : 5000));
    }
  }

  throw new Error(lastError || "GitHub workflow dispatch epäonnistui.");
}

export default {
  async scheduled(controller, env, ctx) {
    await dispatchWorkflow(env);
  },
};
