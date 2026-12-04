const base = '/api/margin/v1/workspaces';

export function workspacePath(id, action = '', fields = {}) {
  const query = new URLSearchParams(Object.entries(fields).filter(([, value]) => value !== '' && value != null));
  return `${base}${id ? `/${encodeURIComponent(id)}` : ''}${action ? `/${action}` : ''}${query.size ? `?${query}` : ''}`;
}

export async function request(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: typeof body === 'string' ? body : JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || '请求失败');
    error.payload = data;
    error.status = response.status;
    throw error;
  }
  return data;
}

export async function readFile(file) {
  if (!file || file.size > 4 * 1024 * 1024) throw new Error('请选择不超过 4 MiB 的 JSON 文件');
  try { return new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()); }
  catch { throw new Error('文件需要有效的 UTF-8 JSON'); }
}
