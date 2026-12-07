/** In-app links for infrastructure and profile pages. */
const enc = encodeURIComponent;

export const hostLink = (hostId: string) => `/infrastructure/hosts/${enc(hostId)}`;
export const agentProfileLink = (profileId: string) => `/agents/profiles/${enc(profileId)}`;
export const executionProfileLink = (profileId: string) => `/agents/execution-profiles/${enc(profileId)}`;
export const jobLink = (jobId: string) => `/orchestrator/jobs/${enc(jobId)}`;
