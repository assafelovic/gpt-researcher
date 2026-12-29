import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkMcp, mcpPlaceholders, mcpServers, MCP_PRESETS } from '../../frontend/nextjs/lib/research/mcp.ts';

test('MCP Settings accepts string arguments supported by the backend', () => {
  const server = {
    name: 'filesystem',
    command: 'npx',
    args: '-y  @modelcontextprotocol/server-filesystem\t/path/to/allowed/directory',
  };
  const text = JSON.stringify([server]);
  const check = checkMcp(text);

  assert.equal(check.state, 'ready');
  assert.deepEqual(mcpPlaceholders(check.servers), ['filesystem: /path/to/allowed/directory']);
  assert.deepEqual(mcpServers(text), [server]);
});

test('invalid argument shapes show an error instead of crashing Settings', () => {
  for (const args of [null, { first: '-y' }, 42, ['-y', 42]]) {
    const check = checkMcp(JSON.stringify([{ name: 'example', command: 'npx', args }]));
    assert.equal(check.state, 'invalid');
    assert.match(check.message, /args/);
    assert.deepEqual(mcpPlaceholders(check.servers), []);
  }
});

test('MCP presets and servers without arguments keep their existing behaviour', () => {
  const servers = [...MCP_PRESETS.map(preset => preset.server), { name: 'http', connection_url: 'https://example.com/mcp' }];
  const check = checkMcp(JSON.stringify(servers));

  assert.equal(check.state, 'ready');
  assert.deepEqual(mcpPlaceholders(check.servers), [
    'github: GITHUB_PERSONAL_ACCESS_TOKEN',
    'tavily: TAVILY_API_KEY',
    'filesystem: /path/to/allowed/directory',
  ]);
});

test('string arguments are sent unchanged, including literal quotes', () => {
  const server = { name: 'example', command: 'python', args: '--option "two words"' };
  const text = JSON.stringify([server]);
  const check = checkMcp(text);

  assert.equal(check.state, 'ready');
  assert.deepEqual(mcpPlaceholders(check.servers), []);
  assert.deepEqual(mcpServers(text), [server]);
});
