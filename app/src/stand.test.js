// Проверяем новый OAuth-прокси и обновление сессии без настоящего стенда.
const keys = ['REACT_APP_STAND_URL', 'REACT_APP_STAND_TOKEN_URL', 'REACT_APP_CLIENT_ID', 'REACT_APP_CLIENT_SECRET'];
const original = Object.fromEntries(keys.map((key) => [key, process.env[key]]));

beforeEach(() => {
  jest.resetModules();
  window.sessionStorage.clear();
  process.env.REACT_APP_STAND_URL = 'https://stand.example';
  process.env.REACT_APP_STAND_TOKEN_URL = '/oauth/token';
  process.env.REACT_APP_CLIENT_ID = 'test-client';
  process.env.REACT_APP_CLIENT_SECRET = 'test-secret';
  global.fetch = jest.fn();
});

afterEach(() => {
  keys.forEach((key) => {
    if (original[key] === undefined) delete process.env[key];
    else process.env[key] = original[key];
  });
  window.sessionStorage.clear();
  delete global.fetch;
});

const response = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body });

test('вход через относительный прокси не отправляет Basic и секрет команды из браузера', async () => {
  fetch.mockResolvedValue(response(200, { access_token: 'token', refresh_token: 'refresh' }));
  const { login, getSession } = require('./stand');
  await login('9000000001', 'p+@');

  expect(getSession().access_token).toBe('token');
  expect(fetch).toHaveBeenCalledTimes(1);
  const [url, request] = fetch.mock.calls[0];
  expect(url).toBe('/oauth/token');
  expect(request.headers).toEqual({ 'Content-Type': 'application/x-www-form-urlencoded' });
  expect(request.headers.Authorization).toBeUndefined();
  expect(Object.fromEntries(new URLSearchParams(request.body))).toEqual({
    grant_type: 'password',
    username: '9000000001',
    password: 'p+@',
  });
  expect(JSON.stringify(request)).not.toContain('test-secret');
});

test('истёкший токен обновляется через прокси и профиль запрашивается с новым Bearer', async () => {
  fetch
    .mockResolvedValueOnce(response(200, { access_token: 'old-token', refresh_token: 'old-refresh' }))
    .mockResolvedValueOnce(response(401, { code: 10121, message: 'Истёк срок токена' }))
    .mockResolvedValueOnce(response(200, { access_token: 'new-token', refresh_token: 'new-refresh' }))
    .mockResolvedValueOnce(response(200, { owner: { msisdn: '9000000001' } }));
  const { login, getProfile, getSession } = require('./stand');
  await login('9000000001', 'password');
  expect(await getProfile()).toEqual({ owner: { msisdn: '9000000001' } });

  expect(fetch).toHaveBeenCalledTimes(4);
  expect(fetch.mock.calls[1][0]).toBe('https://stand.example/profile');
  expect(fetch.mock.calls[1][1].headers.Authorization).toBe('Bearer old-token');
  const [refreshUrl, refreshRequest] = fetch.mock.calls[2];
  expect(refreshUrl).toBe('/oauth/token');
  expect(refreshRequest.headers.Authorization).toBeUndefined();
  expect(Object.fromEntries(new URLSearchParams(refreshRequest.body))).toEqual({
    grant_type: 'refresh_token',
    refresh_token: 'old-refresh',
  });
  expect(fetch.mock.calls[3][1].headers.Authorization).toBe('Bearer new-token');
  expect(getSession().refresh_token).toBe('new-refresh');
});

test.each([
  [10003, 'Номер отключён.'],
  [10030, 'Корпоративный абонент.'],
])('ошибка %s, возвращённая прокси, сохраняет статус и код', async (code, message) => {
  fetch.mockResolvedValue(response(403, { code, message }));
  const { login, getSession } = require('./stand');
  await expect(login('9000000012', 'password')).rejects.toMatchObject({ status: 403, code, message });
  expect(getSession()).toBeNull();
  expect(fetch.mock.calls[0][0]).toBe('/oauth/token');
});

test('старый прямой режим остаётся совместимым для тестового окружения', async () => {
  delete process.env.REACT_APP_STAND_TOKEN_URL;
  fetch.mockResolvedValue(response(200, { access_token: 'token', refresh_token: 'refresh' }));
  const { login } = require('./stand');
  await login('9000000001', 'password');
  const [url, request] = fetch.mock.calls[0];
  expect(url).toBe('https://stand.example/oauth/token');
  expect(request.headers.Authorization).toBe(`Basic ${btoa('test-client:test-secret')}`);
});
