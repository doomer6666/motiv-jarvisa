import { TextDecoder } from 'util';

// Мок HTTP-ответа агента: проверяем настоящий парсер SSE, не ходя в сеть.
const originalAgentUrl = process.env.REACT_APP_AGENT_URL;
const originalTextDecoder = global.TextDecoder;

beforeEach(() => {
  jest.resetModules();
  process.env.REACT_APP_AGENT_URL = 'https://agent.example/chat';
  global.TextDecoder = TextDecoder;
  global.fetch = jest.fn();
});

afterEach(() => {
  if (originalAgentUrl === undefined) delete process.env.REACT_APP_AGENT_URL;
  else process.env.REACT_APP_AGENT_URL = originalAgentUrl;
  global.TextDecoder = originalTextDecoder;
  delete global.fetch;
});

const collect = async (generator) => {
  const events = [];
  for await (const event of generator) events.push(event);
  return events;
};

test('читает моковый поток SSE с событиями и дроблением UTF-8 по чанкам', async () => {
  const expected = [
    { type: 'status', label: 'Проверяю…' },
    {
      type: 'message',
      text: 'Баланс отрицательный.',
      buttons: [{ kind: 'topup', label: 'Пополнить', amount: 52.34 }],
    },
    { type: 'card', title: 'Остатки', rows: [{ label: 'Интернет', value: '4,5 ГБ' }] },
    { type: 'handoff', summary: 'Нужен оператор', question: 'Нет интернета', checked: ['баланс'] },
  ];
  const data = Buffer.from(expected.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(''), 'utf8');
  // Один чанк заканчивается внутри многобайтовой русской буквы.
  const firstCyrillicByte = data.indexOf(Buffer.from('Проверяю', 'utf8'));
  const chunks = [
    data.subarray(0, firstCyrillicByte + 1),
    data.subarray(firstCyrillicByte + 1, firstCyrillicByte + 13),
    data.subarray(firstCyrillicByte + 13),
  ];
  const reader = {
    read: jest
      .fn()
      .mockResolvedValueOnce({ value: chunks[0], done: false })
      .mockResolvedValueOnce({ value: chunks[1], done: false })
      .mockResolvedValueOnce({ value: chunks[2], done: false })
      .mockResolvedValueOnce({ done: true }),
  };
  fetch.mockResolvedValue({
    ok: true,
    headers: { get: () => 'text/event-stream' },
    body: { getReader: () => reader },
  });
  const { runAgent } = require('./agent');
  const request = { message: 'Нет интернета', history: [], token: 'subscriber-token' };

  expect(await collect(runAgent(request))).toEqual(expected);
  const [url, options] = fetch.mock.calls[0];
  expect(url).toBe('https://agent.example/chat');
  expect(options.headers.Authorization).toBe('Bearer subscriber-token');
  expect(JSON.parse(options.body)).toEqual({ message: request.message, history: [] });
});

test('читает моковый JSON-ответ агента', async () => {
  const events = [{ type: 'error', text: 'Сессия истекла.' }];
  fetch.mockResolvedValue({
    ok: true,
    headers: { get: () => 'application/json' },
    json: async () => ({ events }),
  });
  const { runAgent } = require('./agent');
  expect(await collect(runAgent({ message: 'Баланс', history: [], token: 'token' }))).toEqual(events);
});

test('сообщает об ошибке HTTP агента', async () => {
  fetch.mockResolvedValue({ ok: false, status: 503 });
  const { runAgent } = require('./agent');
  await expect(collect(runAgent({ message: 'Баланс', history: [], token: 'token' }))).rejects.toThrow(
    'Агент ответил 503'
  );
});

test('прерывает зависший запрос агента по таймауту', async () => {
  jest.useFakeTimers();
  try {
    fetch.mockImplementation(
      (url, options) =>
        new Promise((resolve, reject) => {
          options.signal.addEventListener('abort', () => {
            const error = new Error('aborted');
            error.name = 'AbortError';
            reject(error);
          });
        })
    );
    const { runAgent, AgentTimeoutError } = require('./agent');
    const run = collect(runAgent({ message: 'Интернет', history: [], token: 'token', timeoutMs: 1000 }));
    await Promise.resolve();
    jest.advanceTimersByTime(1000);
    await expect(run).rejects.toBeInstanceOf(AgentTimeoutError);
  } finally {
    jest.useRealTimers();
  }
});
