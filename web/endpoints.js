export const defaultPorts = {
  http: 80,
  https: 443,
  ssh: 22,
  sftp: 22,
  rdp: 3389,
  mqtt: 1883,
  mqtts: 8883,
  vnc: 5900,
  smb: 445,
  ws: 80,
  wss: 443,
  ftp: 21,
};
export const schemes = [...Object.keys(defaultPorts), "tcp", "udp"];
export function protocol(uri) {
  return uri.match(/^([a-z][a-z0-9+.-]*):/i)?.[1]?.toLowerCase() || "";
}
export function endpointType(ep) {
  const scheme = protocol(ep.uri);
  return ep.kind || (["http", "https"].includes(scheme) ? "Web" : scheme.toUpperCase());
}
export function endpointPort(uri) {
  return new URL(uri).port || defaultPorts[protocol(uri)];
}
export function changeProtocol(ep, scheme) {
  const address = ep.uri.replace(/^[a-z][a-z0-9+.-]*:\/\//i, "");
  return scheme ? scheme + "://" + address : address;
}
