import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  runApp(const PineGuardApp());
}

class PineGuardApp extends StatefulWidget {
  const PineGuardApp({super.key});
  @override
  State<PineGuardApp> createState() => _PineGuardAppState();
}

class _PineGuardAppState extends State<PineGuardApp> {
  ThemeMode _mode = ThemeMode.light;

  @override
  void initState() {
    super.initState();
    _loadTheme();
  }

  Future<void> _loadTheme() async {
    final sp = await SharedPreferences.getInstance();
    final isDark = sp.getBool('pg_dark') ?? false;
    setState(() => _mode = isDark ? ThemeMode.dark : ThemeMode.light);
  }

  Future<void> _toggleTheme() async {
    final next = _mode == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark;
    final sp = await SharedPreferences.getInstance();
    await sp.setBool('pg_dark', next == ThemeMode.dark);
    setState(() => _mode = next);
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: '脑度中枢',
      debugShowCheckedModeBanner: false,
      themeMode: _mode,
      theme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.light,
        scaffoldBackgroundColor: const Color(0xFFF4F7FB),
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF2563EB), brightness: Brightness.light),
        cardTheme: CardTheme(
          color: Colors.white,
          elevation: 0,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
            side: const BorderSide(color: Color(0xFFE5E9F2)),
          ),
        ),
      ),
      darkTheme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF0B1120),
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF3B82F6), brightness: Brightness.dark),
        cardTheme: CardTheme(
          color: const Color(0xFF131C31),
          elevation: 0,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
            side: const BorderSide(color: Color(0xFF1E293B)),
          ),
        ),
      ),
      home: RootGate(isDark: _mode == ThemeMode.dark, onToggleTheme: _toggleTheme),
    );
  }
}

class ApiClient {
  String baseUrl;
  String token;
  ApiClient({required this.baseUrl, required this.token});

  String get _cleanBase => baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

  Map<String, String> get _headers => {
        'Content-Type': 'application/json',
        if (token.isNotEmpty) 'Authorization': 'Bearer $token',
      };

  Future<Map<String, dynamic>> getJson(String path) async {
    final res = await http.get(Uri.parse('$_cleanBase$path'), headers: _headers).timeout(const Duration(seconds: 8));
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> postJson(String path, [Map<String, dynamic>? body]) async {
    final res = await http
        .post(Uri.parse('$_cleanBase$path'), headers: _headers, body: jsonEncode(body ?? {}))
        .timeout(const Duration(seconds: 15));
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> putJson(String path, Map<String, dynamic> body) async {
    final res = await http
        .put(Uri.parse('$_cleanBase$path'), headers: _headers, body: jsonEncode(body))
        .timeout(const Duration(seconds: 10));
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Uint8List?> getBytes(String path) async {
    final res = await http.get(Uri.parse('$_cleanBase$path'), headers: _headers).timeout(const Duration(seconds: 5));
    if (res.statusCode == 200) return res.bodyBytes;
    return null;
  }
}

class RootGate extends StatefulWidget {
  final bool isDark;
  final VoidCallback onToggleTheme;
  const RootGate({super.key, required this.isDark, required this.onToggleTheme});
  @override
  State<RootGate> createState() => _RootGateState();
}

class _RootGateState extends State<RootGate> {
  ApiClient? _client;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _restore();
  }

  Future<void> _restore() async {
    final sp = await SharedPreferences.getInstance();
    final url = sp.getString('pg_url') ?? '';
    final tok = sp.getString('pg_tok') ?? '';
    if (url.isNotEmpty && tok.isNotEmpty) {
      _client = ApiClient(baseUrl: url, token: tok);
    }
    setState(() => _loading = false);
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    if (_client == null) {
      return LoginPage(onConnected: (client) => setState(() => _client = client));
    }
    return HomeShell(
      client: _client!,
      isDark: widget.isDark,
      onToggleTheme: widget.onToggleTheme,
      onLogout: () async {
        final sp = await SharedPreferences.getInstance();
        await sp.remove('pg_tok');
        setState(() => _client = null);
      },
    );
  }
}

class LoginPage extends StatefulWidget {
  final ValueChanged<ApiClient> onConnected;
  const LoginPage({super.key, required this.onConnected});
  @override
  State<LoginPage> createState() => _LoginPageState();
}

class _LoginPageState extends State<LoginPage> {
  final _urlCtrl = TextEditingController(text: 'http://192.168.10.29:8000');
  final _pwCtrl = TextEditingController(text: 'panelai.cn');
  bool _busy = false;
  String _err = '';

  Future<void> _login() async {
    setState(() {
      _busy = true;
      _err = '';
    });
    try {
      final client = ApiClient(baseUrl: _urlCtrl.text.trim(), token: '');
      final res = await client.postJson('/api/v1/auth/login', {'password': _pwCtrl.text});
      if (res['ok'] == true && (res['api_token'] ?? '').toString().isNotEmpty) {
        client.token = res['api_token'].toString();
        final sp = await SharedPreferences.getInstance();
        await sp.setString('pg_url', client.baseUrl);
        await sp.setString('pg_tok', client.token);
        widget.onConnected(client);
      } else {
        setState(() => _err = res['error']?.toString() ?? '登录失败');
      }
    } catch (e) {
      setState(() => _err = '无法连接松果中枢：$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: Card(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text('脑度中枢 · Naodu Hub', style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 6),
                  const Text('家庭 AI 感知与局域网总控平台', style: TextStyle(color: Colors.grey, fontSize: 13)),
                  const SizedBox(height: 20),
                  TextField(controller: _urlCtrl, decoration: const InputDecoration(labelText: '设备地址（局域网或 Tailscale）', border: OutlineInputBorder())),
                  const SizedBox(height: 12),
                  TextField(controller: _pwCtrl, obscureText: true, decoration: const InputDecoration(labelText: '管理密码', border: OutlineInputBorder())),
                  if (_err.isNotEmpty) ...[
                    const SizedBox(height: 10),
                    Text(_err, style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                  ],
                  const SizedBox(height: 18),
                  FilledButton(
                    onPressed: _busy ? null : _login,
                    style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 14)),
                    child: _busy ? const SizedBox(height: 18, width: 18, child: CircularProgressIndicator(strokeWidth: 2)) : const Text('进入控制台'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class HomeShell extends StatefulWidget {
  final ApiClient client;
  final bool isDark;
  final VoidCallback onToggleTheme;
  final VoidCallback onLogout;
  const HomeShell({super.key, required this.client, required this.isDark, required this.onToggleTheme, required this.onLogout});
  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _idx = 0;

  @override
  Widget build(BuildContext context) {
    final pages = [
      WorkbenchTab(client: widget.client, onJump: (i) => setState(() => _idx = i)),
      DoorGuardTab(client: widget.client),
      OcrAndAgentTab(client: widget.client),
      LanAndEventsTab(client: widget.client),
      ConfigTab(client: widget.client, onLogout: widget.onLogout),
    ];
    return Scaffold(
      appBar: AppBar(
        title: const Text('脑度中枢', style: TextStyle(fontWeight: FontWeight.bold)),
        actions: [
          IconButton(
            tooltip: '切换白天/黑暗模式',
            icon: Icon(widget.isDark ? Icons.wb_sunny_outlined : Icons.dark_mode_outlined),
            onPressed: widget.onToggleTheme,
          ),
        ],
      ),
      body: pages[_idx],
      bottomNavigationBar: NavigationBar(
        selectedIndex: _idx,
        onDestinationSelected: (i) => setState(() => _idx = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.dashboard_outlined), selectedIcon: Icon(Icons.dashboard), label: '工作台'),
          NavigationDestination(icon: Icon(Icons.videocam_outlined), selectedIcon: Icon(Icons.videocam), label: '看门'),
          NavigationDestination(icon: Icon(Icons.auto_awesome_outlined), selectedIcon: Icon(Icons.auto_awesome), label: 'AI/OCR'),
          NavigationDestination(icon: Icon(Icons.devices_outlined), selectedIcon: Icon(Icons.devices), label: '录像/全屋'),
          NavigationDestination(icon: Icon(Icons.tune_outlined), selectedIcon: Icon(Icons.tune), label: '配置源'),
        ],
      ),
    );
  }
}

class WorkbenchTab extends StatefulWidget {
  final ApiClient client;
  final ValueChanged<int> onJump;
  const WorkbenchTab({super.key, required this.client, required this.onJump});
  @override
  State<WorkbenchTab> createState() => _WorkbenchTabState();
}

class _WorkbenchTabState extends State<WorkbenchTab> {
  Map<String, dynamic> _health = {};
  Map<String, dynamic> _modules = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final h = await widget.client.getJson('/api/v1/health');
      final m = await widget.client.getJson('/api/v1/modules');
      if (mounted) {
        setState(() {
          _health = h;
          _modules = (m['modules'] as Map<String, dynamic>?) ?? {};
        });
      }
    } catch (_) {}
  }

  Future<void> _toggleMod(String id, bool val) async {
    await widget.client.putJson('/api/v1/config/modules', {id: val});
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final cards = [
      ('doorguard', '门口 AI 看护', 'YOLO + 多帧 MiniCPM-V + 录像存 NAS', Icons.videocam, 1),
      ('ocr_scanner', '文档 OCR 扫描', 'MiniCPM-OCR 扫快递单/发票/文档', Icons.document_scanner, 2),
      ('agent_cpm', 'AI 助理 (Agent)', '自然语言调度看门、查天气、控设备', Icons.smart_toy, 2),
      ('lan_sentinel', '全屋节点总控', '局域网在线看板 + WOL 开机/重启', Icons.router, 3),
    ];
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      const Icon(Icons.circle, size: 10, color: Color(0xFF10B981)),
                      const SizedBox(width: 8),
                      Text('松果 CAM 在线 · ${_health['ip'] ?? '-'}', style: const TextStyle(fontWeight: FontWeight.bold)),
                      const Spacer(),
                      Text('${_health['fps'] ?? 0} FPS', style: const TextStyle(color: Color(0xFF2563EB), fontWeight: FontWeight.bold)),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Text('天气：${_health['weather']?['summary'] ?? '-'}  |  缓存：${_health['cache_mb'] ?? 0} MB', style: const TextStyle(fontSize: 12, color: Colors.grey)),
                ],
              ),
            ),
          ),
          const SizedBox(height: 10),
          ...cards.map((c) {
            final on = _modules[c.$1] == true;
            return Card(
              margin: const EdgeInsets.only(bottom: 10),
              child: ListTile(
                leading: CircleAvatar(backgroundColor: const Color(0xFF2563EB).withOpacity(0.12), child: Icon(c.$4, color: const Color(0xFF2563EB))),
                title: Text(c.$2, style: const TextStyle(fontWeight: FontWeight.bold)),
                subtitle: Text(c.$3, style: const TextStyle(fontSize: 12)),
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Switch(value: on, onChanged: (v) => _toggleMod(c.$1, v)),
                    IconButton(icon: const Icon(Icons.arrow_forward_ios, size: 16), onPressed: () => widget.onJump(c.$5)),
                  ],
                ),
              ),
            );
          }),
        ],
      ),
    );
  }
}

class DoorGuardTab extends StatefulWidget {
  final ApiClient client;
  const DoorGuardTab({super.key, required this.client});
  @override
  State<DoorGuardTab> createState() => _DoorGuardTabState();
}

class _DoorGuardTabState extends State<DoorGuardTab> {
  Uint8List? _frame;
  Map<String, dynamic> _health = {};
  Timer? _timer;
  bool _previewOn = false;
  bool _fetching = false;
  final _ttsCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _refreshHealth();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _togglePreview() {
    setState(() => _previewOn = !_previewOn);
    if (_previewOn) {
      _pollFrame();
      _timer = Timer.periodic(const Duration(milliseconds: 350), (_) => _pollFrame());
    } else {
      _timer?.cancel();
      setState(() => _frame = null);
    }
  }

  Future<void> _pollFrame() async {
    if (_fetching || !_previewOn) return;
    _fetching = true;
    try {
      final bytes = await widget.client.getBytes('/api/v1/camera/snapshot');
      if (mounted && bytes != null && _previewOn) setState(() => _frame = bytes);
    } catch (_) {} finally {
      _fetching = false;
    }
  }

  Future<void> _refreshHealth() async {
    try {
      final d = await widget.client.getJson('/api/v1/health');
      if (mounted) setState(() => _health = d);
    } catch (_) {}
  }

  void _snack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg), duration: const Duration(seconds: 2)));
  }

  @override
  Widget build(BuildContext context) {
    final mode = (_health['audio_mode'] ?? 'silent').toString();
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        AspectRatio(
          aspectRatio: 4 / 3,
          child: Container(
            decoration: BoxDecoration(color: const Color(0xFF0B1120), borderRadius: BorderRadius.circular(14)),
            clipBehavior: Clip.antiAlias,
            child: _previewOn
                ? (_frame != null ? Image.memory(_frame!, gaplessPlayback: true, fit: BoxFit.contain) : const Center(child: CircularProgressIndicator()))
                : Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Icon(Icons.videocam_off, size: 42, color: Colors.grey),
                        const SizedBox(height: 8),
                        const Text('实时预览已关闭（省流量）', style: TextStyle(color: Colors.white70)),
                        const SizedBox(height: 12),
                        FilledButton.icon(onPressed: _togglePreview, icon: const Icon(Icons.play_arrow), label: const Text('开启实时预览')),
                      ],
                    ),
                  ),
          ),
        ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.tonalIcon(
              onPressed: _togglePreview,
              icon: Icon(_previewOn ? Icons.stop : Icons.play_arrow, size: 18),
              label: Text(_previewOn ? '关闭预览' : '开启预览'),
            ),
            FilledButton.tonalIcon(
              onPressed: () async {
                final r = await widget.client.postJson('/api/v1/camera/snapshot');
                _snack(r['ok'] == true ? '已抓拍：${r['snapshot_file']}' : '抓拍失败');
              },
              icon: const Icon(Icons.camera_alt, size: 18),
              label: const Text('抓拍'),
            ),
            FilledButton.tonalIcon(
              onPressed: () async {
                final r = await widget.client.postJson('/api/v1/camera/record', {'duration_sec': 15});
                _snack(r['ok'] == true ? '已开始录制 15 秒' : '录像失败');
              },
              icon: const Icon(Icons.fiber_manual_record, size: 18, color: Colors.redAccent),
              label: const Text('录 15 秒'),
            ),
            FilledButton.tonalIcon(
              onPressed: () async {
                _snack('正在连拍 3 帧交由 MiniCPM-V 分析...');
                final r = await widget.client.postJson('/api/v1/vision/analyze');
                _snack('${r['behavior'] ?? ''}: ${r['summary'] ?? ''}');
              },
              icon: const Icon(Icons.psychology, size: 18),
              label: const Text('多帧 AI 识别'),
            ),
          ],
        ),
        const SizedBox(height: 14),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('声音策略（随时切换静音 / 外放）', style: TextStyle(fontWeight: FontWeight.bold)),
                const SizedBox(height: 10),
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: 'silent', label: Text('静音')),
                    ButtonSegment(value: 'smart', label: Text('智能威慑')),
                    ButtonSegment(value: 'manual', label: Text('手动')),
                  ],
                  selected: {mode},
                  onSelectionChanged: (s) async {
                    await widget.client.putJson('/api/v1/audio/mode', {'audio_mode': s.first});
                    _refreshHealth();
                  },
                ),
                const SizedBox(height: 14),
                Row(
                  children: [
                    Expanded(child: TextField(controller: _ttsCtrl, decoration: const InputDecoration(hintText: '输入要播报的话（VoxCPM2）', isDense: true, border: OutlineInputBorder()))),
                    const SizedBox(width: 8),
                    FilledButton(
                      onPressed: () async {
                        if (_ttsCtrl.text.trim().isEmpty) return;
                        final r = await widget.client.postJson('/api/v1/tts/speak', {'text': _ttsCtrl.text.trim()});
                        _snack(r['message']?.toString() ?? '已播报');
                      },
                      child: const Text('喊话'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class OcrAndAgentTab extends StatefulWidget {
  final ApiClient client;
  const OcrAndAgentTab({super.key, required this.client});
  @override
  State<OcrAndAgentTab> createState() => _OcrAndAgentTabState();
}

class _OcrAndAgentTabState extends State<OcrAndAgentTab> {
  String _ocrText = '点击下方按钮拍摄并识别镜头前的快递单、发票或文档';
  final _agentCtrl = TextEditingController();
  String _agentReply = '试试输入：查看门口画面 / 查天气 / 扫描家里设备 / 唤醒电脑';
  bool _busy = false;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text('📄 MiniCPM-OCR 文档 / 快递单扫描', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(color: Theme.of(context).scaffoldBackgroundColor, borderRadius: BorderRadius.circular(10)),
                  child: SelectableText(_ocrText, style: const TextStyle(fontSize: 13)),
                ),
                const SizedBox(height: 10),
                FilledButton.icon(
                  onPressed: _busy
                      ? null
                      : () async {
                          setState(() => _busy = true);
                          try {
                            final r = await widget.client.postJson('/api/v1/ocr/scan', {'push_feishu': false});
                            setState(() => _ocrText = r['ok'] == true ? (r['text']?.toString() ?? '') : '识别失败：${r['error']}');
                          } finally {
                            if (mounted) setState(() => _busy = false);
                          }
                        },
                  icon: const Icon(Icons.document_scanner),
                  label: const Text('立即拍摄并 OCR 识别'),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text('🤖 Agent CPM 智能助理', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(color: Theme.of(context).scaffoldBackgroundColor, borderRadius: BorderRadius.circular(10)),
                  child: SelectableText(_agentReply, style: const TextStyle(fontSize: 13)),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(child: TextField(controller: _agentCtrl, decoration: const InputDecoration(hintText: '对松果中枢下达指令...', isDense: true, border: OutlineInputBorder()))),
                    const SizedBox(width: 8),
                    FilledButton(
                      onPressed: () async {
                        final msg = _agentCtrl.text.trim();
                        if (msg.isEmpty) return;
                        _agentCtrl.clear();
                        final r = await widget.client.postJson('/api/v1/agent/run', {'message': msg});
                        setState(() => _agentReply = '[${r['tool'] ?? 'chat'}] ${r['reply'] ?? ''}\n${r['result'] ?? ''}');
                      },
                      child: const Text('执行'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class LanAndEventsTab extends StatefulWidget {
  final ApiClient client;
  const LanAndEventsTab({super.key, required this.client});
  @override
  State<LanAndEventsTab> createState() => _LanAndEventsTabState();
}

class _LanAndEventsTabState extends State<LanAndEventsTab> {
  List<dynamic> _devices = [];
  List<dynamic> _events = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final l = await widget.client.getJson('/api/v1/lan/devices');
    final e = await widget.client.getJson('/api/v1/events?limit=20');
    if (mounted) {
      setState(() {
        _devices = (l['devices'] as List?) ?? [];
        _events = (e['events'] as List?) ?? [];
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Row(
            children: [
              const Text('全屋联网设备', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
              const Spacer(),
              TextButton.icon(
                onPressed: () async {
                  await widget.client.postJson('/api/v1/lan/scan');
                  _load();
                },
                icon: const Icon(Icons.refresh, size: 16),
                label: const Text('扫描'),
              ),
            ],
          ),
          ..._devices.map((raw) {
            final dev = raw as Map<String, dynamic>;
            final acts = (dev['actions'] as List?) ?? [];
            return Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Icon(Icons.circle, size: 10, color: dev['online'] == true ? const Color(0xFF10B981) : Colors.grey),
                        const SizedBox(width: 8),
                        Text(dev['name']?.toString() ?? '', style: const TextStyle(fontWeight: FontWeight.bold)),
                        const Spacer(),
                        Text(dev['ip']?.toString() ?? '', style: const TextStyle(color: Colors.grey, fontSize: 12)),
                      ],
                    ),
                    if (acts.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 8,
                        children: acts.map((a) => OutlinedButton(
                          onPressed: () async {
                            final r = await widget.client.postJson('/api/v1/devices/${dev['id']}/action', {'action': a.toString()});
                            if (!context.mounted) return;
                            ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(r['message']?.toString() ?? r['error']?.toString() ?? '完成')));
                          },
                          child: Text(a.toString()),
                        )).toList(),
                      ),
                    ],
                  ],
                ),
              ),
            );
          }),
          const SizedBox(height: 12),
          const Text('最近事件与 NAS 录像', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
          const SizedBox(height: 8),
          ..._events.map((raw) {
            final e = raw as Map<String, dynamic>;
            final locked = e['locked'] == 1;
            return Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: ListTile(
                title: Text('[${(e['risk_level'] ?? 'low').toString().toUpperCase()}] ${e['behavior'] ?? e['event_type']}', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14)),
                subtitle: Text('${e['summary'] ?? ''}\n${e['nas_synced'] == 1 ? "☁️ 已归档 NAS" : "💾 本地缓存"}'),
                isThreeLine: true,
                trailing: IconButton(
                  icon: Icon(locked ? Icons.lock : Icons.lock_open, color: locked ? Colors.amber : Colors.grey),
                  onPressed: () async {
                    await widget.client.postJson('/api/v1/events/${e['id']}/lock', {'locked': !locked});
                    _load();
                  },
                ),
              ),
            );
          }),
        ],
      ),
    );
  }
}

class ConfigTab extends StatefulWidget {
  final ApiClient client;
  final VoidCallback onLogout;
  const ConfigTab({super.key, required this.client, required this.onLogout});
  @override
  State<ConfigTab> createState() => _ConfigTabState();
}

class _ConfigTabState extends State<ConfigTab> {
  final _keyCtrl = TextEditingController();
  final _feishuCtrl = TextEditingController();
  final _webdavCtrl = TextEditingController();
  final _webdavUserCtrl = TextEditingController();
  final _webdavPwdCtrl = TextEditingController();
  String _info = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final d = await widget.client.getJson('/api/v1/config');
    final cfg = d['config'] as Map<String, dynamic>;
    _webdavCtrl.text = cfg['storage']?['webdav_url']?.toString() ?? '';
    _webdavUserCtrl.text = cfg['storage']?['webdav_user']?.toString() ?? '';
    if (mounted) {
      setState(() => _info = '模型 Key：${cfg['models']?['providers']?[0]?['api_key_masked'] ?? '未配置'}  |  飞书：${cfg['notifiers']?['feishu_webhook_masked'] ?? '未配置'}');
    }
  }

  void _snack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('TVBox 式四大配置源', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
                const SizedBox(height: 6),
                Text(_info, style: const TextStyle(color: Colors.grey, fontSize: 12)),
                const SizedBox(height: 12),
                TextField(controller: _keyCtrl, obscureText: true, decoration: const InputDecoration(labelText: 'MAP 模型 API Key', border: OutlineInputBorder())),
                const SizedBox(height: 10),
                TextField(controller: _feishuCtrl, obscureText: true, decoration: const InputDecoration(labelText: '飞书 Webhook', border: OutlineInputBorder())),
                const SizedBox(height: 10),
                TextField(controller: _webdavCtrl, decoration: const InputDecoration(labelText: 'NAS WebDAV 地址', border: OutlineInputBorder())),
                const SizedBox(height: 10),
                TextField(controller: _webdavUserCtrl, decoration: const InputDecoration(labelText: 'NAS 用户名', border: OutlineInputBorder())),
                const SizedBox(height: 10),
                TextField(controller: _webdavPwdCtrl, obscureText: true, decoration: const InputDecoration(labelText: 'NAS 密码', border: OutlineInputBorder())),
                const SizedBox(height: 14),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton(
                      onPressed: () async {
                        if (_keyCtrl.text.trim().isNotEmpty) await widget.client.putJson('/api/v1/config/secrets', {'provider_id': 'mb_vision', 'api_key': _keyCtrl.text.trim()});
                        if (_feishuCtrl.text.trim().isNotEmpty) {
                          await widget.client.putJson('/api/v1/config/secrets', {'feishu_webhook': _feishuCtrl.text.trim()});
                          await widget.client.putJson('/api/v1/config/notifiers', {'feishu_enabled': true});
                        }
                        if (_webdavCtrl.text.trim().isNotEmpty) {
                          await widget.client.putJson('/api/v1/config/storage', {'nas_type': 'webdav', 'webdav_url': _webdavCtrl.text.trim(), 'webdav_user': _webdavUserCtrl.text.trim()});
                        }
                        if (_webdavPwdCtrl.text.isNotEmpty) await widget.client.putJson('/api/v1/config/secrets', {'webdav_password': _webdavPwdCtrl.text});
                        _snack('配置已保存');
                        _load();
                      },
                      child: const Text('保存配置'),
                    ),
                    OutlinedButton(onPressed: () async { final r = await widget.client.postJson('/api/v1/config/test/models'); _snack(r['ok'] == true ? '✅ 模型正常' : '❌ ${r['error']}'); }, child: const Text('测模型')),
                    OutlinedButton(onPressed: () async { final r = await widget.client.postJson('/api/v1/config/test/storage'); _snack(r['ok'] == true ? '✅ NAS 正常' : '❌ ${r['error']}'); }, child: const Text('测 NAS')),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        OutlinedButton(onPressed: widget.onLogout, child: const Text('切换设备 / 退出登录')),
      ],
    );
  }
}
