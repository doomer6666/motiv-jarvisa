import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import LoginScreen from './LoginScreen';
import { getSession, login, logout } from '../stand';

// Ошибки абонентов 12 и 13 возвращает /oauth/token. Проверяем настоящий экран
// и настоящий клиент стенда; сетевой ответ воспроизводит документированный API.
let container;
let root;

global.IS_REACT_ACT_ENVIRONMENT = true;

beforeEach(() => {
  logout();
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  global.fetch = jest.fn();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  logout();
  delete global.fetch;
});

test.each([
  ['9000000012', 10003, 'Номер отключён.'],
  ['9000000013', 10030, 'Корпоративный абонент.'],
])('абонент %s видит ошибку входа, сессия не создаётся', async (msisdn, code, message) => {
  fetch.mockResolvedValue({ ok: false, status: 403, json: async () => ({ code, message }) });
  const onLogin = jest.fn();
  await act(async () => root.render(<LoginScreen onLogin={onLogin} />));
  await act(async () => {
    const select = container.querySelector('select');
    select.value = msisdn;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await act(async () => {
    container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });

  expect(container.querySelector('.form-err').textContent).toBe(message);
  expect(onLogin).not.toHaveBeenCalled();
  expect(getSession()).toBeNull();
  expect(window.sessionStorage.getItem('motiv_stand_session')).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
  const [url, request] = fetch.mock.calls[0];
  const body = new URLSearchParams(request.body);
  expect(url).toMatch(/\/oauth\/token$/);
  expect(request.method).toBe('POST');
  expect(body.get('grant_type')).toBe('password');
  expect(body.get('username')).toBe(msisdn);
  expect(body.get('password')).toBe('motiv2026');
});

test.each([
  ['9000000012', 10003, 'Номер отключён.'],
  ['9000000013', 10030, 'Корпоративный абонент.'],
])('клиент сохраняет статус и код ошибки абонента %s', async (msisdn, code, message) => {
  fetch.mockResolvedValue({ ok: false, status: 403, json: async () => ({ code, message }) });
  await expect(login(msisdn, 'motiv2026')).rejects.toMatchObject({ status: 403, code, message });
  expect(getSession()).toBeNull();
});

test('успешный вход вызывает onLogin и сохраняет сессию', async () => {
  const payload = btoa(JSON.stringify({ subscriber_number: '9000000001' }));
  fetch.mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({
      access_token: `a.${payload}.b`,
      refresh_token: 'refresh',
    }),
  });
  const onLogin = jest.fn();
  await act(async () => root.render(<LoginScreen onLogin={onLogin} />));
  await act(async () => {
    container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });
  expect(onLogin).toHaveBeenCalledTimes(1);
  expect(getSession().msisdn).toBe('9000000001');
});
