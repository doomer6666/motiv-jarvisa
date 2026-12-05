import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import ChatScreen from './ChatScreen';
import { runAgent } from '../agent';
import { getToken, withToken, getProfile, handoff, checkService, confirmService, createPaymentLink } from '../stand';

// UI не зависит от живого агента или стенда: ответы агента — обычные SSE-события.
jest.mock('../agent', () => ({ runAgent: jest.fn() }));
jest.mock('../stand', () => ({
  getToken: jest.fn(() => 'mock-token'),
  withToken: jest.fn((url) => url),
  getProfile: jest.fn(),
  handoff: jest.fn(),
  checkService: jest.fn(),
  confirmService: jest.fn(),
  createPaymentLink: jest.fn(),
  phoneUrl: jest.fn(() => 'https://stand.example/phone'),
}));

global.IS_REACT_ACT_ENVIRONMENT = true;
let container;
let root;

const button = (label) => [...container.querySelectorAll('button')].find((item) => item.textContent.trim() === label);

async function click(label) {
  const element = button(label);
  expect(element).toBeDefined();
  await act(async () => element.click());
}

function mockEvents(events) {
  runAgent.mockImplementation(async function* () {
    yield* events;
  });
}

beforeEach(async () => {
  jest.clearAllMocks();
  getToken.mockReturnValue('mock-token');
  withToken.mockImplementation((url) => url);
  global.fetch = jest.fn(() => {
    throw new Error('В тесте не должно быть сетевых запросов');
  });
  Element.prototype.scrollIntoView = jest.fn();
  getProfile.mockResolvedValue({
    available_services: [
      {
        id: 1740,
        name: 'Пакет 3 ГБ',
        price_rub: 230,
        period: 'разово',
        conditions: 'Условия пакета',
        is_active: false,
        can_activate: true,
      },
    ],
    payment_limit: { limit_rub: 15000, left_rub: 15000 },
  });
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root.render(<ChatScreen />));
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  delete global.fetch;
});

test('чат показывает моковые статус, текст, карточку и кнопки агента', async () => {
  mockEvents([
    { type: 'status', label: 'Проверяю баланс…' },
    {
      type: 'message',
      text: 'Баланс проверен.',
      buttons: [
        { kind: 'topup', label: 'Пополнить на 193,01 ₽', amount: 193.01 },
        { kind: 'service', label: 'Подключить пакет', service_id: 1740, action: 'activate' },
      ],
    },
    {
      type: 'card',
      title: 'Ваш тариф',
      rows: [
        { label: 'Баланс', value: '120,00 ₽' },
        { label: 'Интернет', value: '4,5 ГБ' },
      ],
    },
  ]);
  await click('Не работает интернет');
  expect(runAgent).toHaveBeenCalledWith({ message: 'Не работает интернет', history: [], token: 'mock-token' });
  expect(container.textContent).toContain('Проверяю баланс…');
  expect(container.textContent).toContain('Баланс проверен.');
  expect(container.textContent).toContain('Ваш тариф');
  expect(container.textContent).toContain('120,00 ₽');
  expect(container.textContent).toContain('4,5 ГБ');
  expect(button('Пополнить на 193,01 ₽')).toBeDefined();
  expect(button('Подключить пакет')).toBeDefined();
  expect(global.fetch).not.toHaveBeenCalled();
});

test('кнопки услуги и пополнения не выполняют действия без подтверждения человека', async () => {
  mockEvents([
    {
      type: 'message',
      text: 'Выберите действие.',
      buttons: [
        { kind: 'service', label: 'Подключить пакет', service_id: 1740, action: 'activate' },
        { kind: 'topup', label: 'Пополнить на 193,01 ₽', amount: 193.01 },
      ],
    },
  ]);
  await click('Не работает интернет');
  await click('Подключить пакет');
  expect(container.textContent).toContain('Подключить «Пакет 3 ГБ»?');
  expect(checkService).not.toHaveBeenCalled();
  expect(confirmService).not.toHaveBeenCalled();
  await click('Отмена');
  await click('Пополнить на 193,01 ₽');
  expect(container.querySelector('.sheet input').value).toBe('193,01');
  expect(createPaymentLink).not.toHaveBeenCalled();
  expect(global.fetch).not.toHaveBeenCalled();
});

test('ответ-кнопка передаёт в агента историю сообщений и карточек', async () => {
  runAgent.mockImplementationOnce(async function* () {
    yield {
      type: 'card',
      title: 'Баланс',
      rows: [{ label: 'Осталось', value: '120,00 ₽' }],
      buttons: [{ kind: 'reply', label: 'Проверить ещё раз', text: 'Проверьте баланс' }],
    };
  });
  runAgent.mockImplementationOnce(async function* () {
    yield { type: 'message', text: 'Готово.' };
  });
  await click('Сколько у меня осталось ГБ?');
  await click('Проверить ещё раз');
  expect(runAgent).toHaveBeenLastCalledWith({
    message: 'Проверьте баланс',
    token: 'mock-token',
    history: [
      { role: 'user', content: 'Сколько у меня осталось ГБ?' },
      { role: 'assistant', content: 'Баланс\nОсталось: 120,00 ₽' },
    ],
  });
  expect(container.textContent).toContain('Готово.');
});

test('событие handoff от мокового агента один раз передаёт данные оператору', async () => {
  handoff.mockResolvedValue({ message: 'Передано оператору.', ticket_id: 'T-42' });
  mockEvents([
    {
      type: 'handoff',
      summary: 'Не помогла проверка APN',
      question: 'Нет интернета',
      checked: ['баланс', 'пакеты'],
      intent: 'internet',
    },
  ]);
  await click('Не работает интернет');
  expect(handoff).toHaveBeenCalledTimes(1);
  expect(handoff).toHaveBeenCalledWith({
    summary: 'Не помогла проверка APN',
    question: 'Нет интернета',
    checked: ['баланс', 'пакеты'],
    intent: 'internet',
  });
  expect(container.textContent).toContain('Передано оператору.');
  expect(container.textContent).toContain('T-42');
  expect(container.textContent).toContain('Оператор поддержки');
});

test('чат показывает ошибку, которую вернул моковый агент', async () => {
  mockEvents([{ type: 'error', text: 'Сессия истекла. Войдите заново.' }]);
  await click('Не работает интернет');
  expect(container.querySelector('.msg.err').textContent).toContain('Сессия истекла.');
  expect(global.fetch).not.toHaveBeenCalled();
});
