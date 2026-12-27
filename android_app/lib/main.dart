import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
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
    if (mounted) setState(() => _mode = isDark ? ThemeMode.dark : ThemeMode.light);
  }

  Future<void> _toggleTheme() async {
    final next = _mode == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark;
    final sp = await SharedPreferences.getInstance();
    await sp.setBool('pg_dark', next == ThemeMode.dark);
    if (mounted) setState(() => _mode = next);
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
        scaffoldBackgroundColor: const Color(0xFFF3F4F6),
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF2563EB), brightness: Brightness.light),
        cardTheme: CardTheme(
          color: Colors.white,
          elevation: 0,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
            side: const BorderSide(color: Color(0xFFE5E7EB)),
          ),
        ),
      ),
      darkTheme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF0B1121),
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF3B82F6), brightness: Brightness.dark),
        cardTheme: CardTheme(
          color: const Color(0xFF111827),
          elevation: 0,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
            side: const BorderSide(color: Color(0xFF1F2937)),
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

  String mediaUrl(String path) {
    final sep = path.contains('?') ? '&' : '?';
    return '$_cleanBase$path${sep}token=${Uri.encodeComponent(token)}';
  }

  Future<Map<String, dynamic>> getJson(String path) async {
    final res = await http.get(Uri.parse('$_cleanBase$path'), headers: _headers).timeout(const Duration(seconds: 10));
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> postJson(String path, [Map<String, dynamic>? body]) async {
    final res = await http
        .post(Uri.parse('$_cleanBase$path'), headers: _headers, body: jsonEncode(body ?? {}))
        .timeout(const Duration(seconds: 25));
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> putJson(String path, Object body) async {
    final res = await http
        .put(Uri.parse('$_cleanBase$path'), headers: _headers, body: jsonEncode(body))
        .timeout(const Duration(seconds: 12));
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> deleteJson(String path) async {
    final res = await http.delete(Uri.parse('$_cleanBase$path'), headers: _headers).timeout(const Duration(seconds: 10));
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
    if (mounted) setState(() => _loading = false);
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
        if (mounted) setState(() => _client = null);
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
  final _userCtrl = TextEditingController(text: 'naodu');
  final _pwCtrl = TextEditingController();
  bool _busy = false;
  bool _hidePw = true;
  String _err = '';

  @override
  void initState() {
    super.initState();
    _loadSavedUrl();
  }

  Future<void> _loadSavedUrl() async {
    final sp = await SharedPreferences.getInstance();
    final saved = sp.getString('pg_url');
    if (saved != null && saved.isNotEmpty && mounted) {
      _urlCtrl.text = saved;
    }
  }

  Future<void> _login() async {
    setState(() {
      _busy = true;
      _err = '';
    });
    try {
      final url = _urlCtrl.text.trim();
      final client = ApiClient(baseUrl: url, token: '');
      final res = await client.postJson('/api/v1/auth/login', {
        'username': _userCtrl.text.trim().isEmpty ? 'naodu' : _userCtrl.text.trim(),
        'password': _pwCtrl.text,
      });
      if (res['ok'] == true && (res['api_token'] ?? '').toString().isNotEmpty) {
        client.token = res['api_token'].toString();
        final sp = await SharedPreferences.getInstance();
        await sp.setString('pg_url', client.baseUrl);
        await sp.setString('pg_tok', client.token);
        widget.onConnected(client);
      } else {
        setState(() => _err = res['error']?.toString() ?? '账号或密码错误');
      }
    } catch (e) {
      setState(() => _err = '无法连接设备：$e');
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
                  Row(
                    children: [
                      ClipRRect(
                        borderRadius: BorderRadius.circular(10),
                        child: Image.asset('assets/logo.webp', width: 42, height: 42, fit: BoxFit.cover),
                      ),
                      const SizedBox(width: 12),
                      const Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text('脑度中枢', style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
                          Text('看得见的家，懂你的 AI', style: TextStyle(color: Colors.grey, fontSize: 12.5)),
                        ],
                      ),
                    ],
                  ),
                  const SizedBox(height: 22),
                  TextField(
                    controller: _urlCtrl,
                    decoration: const InputDecoration(
                      labelText: '设备地址（局域网或 Tailscale IP）',
                      prefixIcon: Icon(Icons.link),
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _userCtrl,
                    decoration: const InputDecoration(
                      labelText: '账号',
                      prefixIcon: Icon(Icons.person_outline),
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _pwCtrl,
                    obscureText: _hidePw,
                    onSubmitted: (_) => _login(),
                    decoration: InputDecoration(
                      labelText: '密码',
                      prefixIcon: const Icon(Icons.lock_outline),
                      suffixIcon: IconButton(
                        icon: Icon(_hidePw ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                        onPressed: () => setState(() => _hidePw = !_hidePw),
                      ),
                      border: const OutlineInputBorder(),
                    ),
                  ),
                  if (_err.isNotEmpty) ...[
                    const SizedBox(height: 10),
                    Text(_err, style: const TextStyle(color: Colors.redAccent, fontSize: 12.5)),
                  ],
                  const SizedBox(height: 18),
                  FilledButton(
                    onPressed: _busy ? null : _login,
                    style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 14)),
                    child: _busy
                        ? const SizedBox(height: 18, width: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                        : const Text('登录', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold)),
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
  Timer? _callTimer;
  int _lastCallId = 0;
  bool _callDialogOpen = false;
  bool _autoOpenPreview = false;

  @override
  void initState() {
    super.initState();
    _callTimer = Timer.periodic(const Duration(seconds: 3), (_) => _pollIncomingCall());
  }

  @override
  void dispose() {
    _callTimer?.cancel();
    super.dispose();
  }

  Future<void> _pollIncomingCall() async {
    if (_callDialogOpen || !mounted) return;
    try {
      final h = await widget.client.getJson('/api/v1/health');
      final call = h['active_call'] as Map<String, dynamic>?;
      if (call != null && call['active'] == true) {
        final evId = (call['event_id'] ?? 0) as int;
        if (evId > 0 && evId != _lastCallId && mounted) {
          _lastCallId = evId;
          _showCallDialog(call['snapshot']?.toString() ?? '');
        }
      }
    } catch (_) {}
  }

  Future<void> _showCallDialog(String snap) async {
    _callDialogOpen = true;
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        title: const Row(
          children: [
            Icon(Icons.call, color: Color(0xFF10B981)),
            SizedBox(width: 8),
            Text('门口一键呼叫家长'),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text('门口屏幕发起了实时通话请求，点击接听即可查看画面并语音喊话回复。', style: TextStyle(fontSize: 13)),
            if (snap.isNotEmpty) ...[
              const SizedBox(height: 12),
              ClipRRect(
                borderRadius: BorderRadius.circular(10),
                child: Image.network(
                  widget.client.mediaUrl('/api/v1/media/snapshots/$snap'),
                  height: 170,
                  width: double.infinity,
                  fit: BoxFit.cover,
                  errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                ),
              ),
            ],
          ],
        ),
        actions: [
          TextButton(
            onPressed: () async {
              Navigator.of(ctx).pop();
              await widget.client.postJson('/api/v1/doorbell/hangup').catchError((_) => <String, dynamic>{});
            },
            child: const Text('挂断', style: TextStyle(color: Colors.redAccent)),
          ),
          FilledButton(
            onPressed: () {
              Navigator.of(ctx).pop();
              setState(() {
                _autoOpenPreview = true;
                _idx = 1;
              });
            },
            child: const Text('接听查看'),
          ),
        ],
      ),
    );
    _callDialogOpen = false;
  }

  @override
  Widget build(BuildContext context) {
    final pages = [
      HomeTab(client: widget.client, onJump: (i) => setState(() => _idx = i)),
      DoorGuardTab(
        client: widget.client,
        autoPreview: _autoOpenPreview,
        onAutoPreviewConsumed: () => _autoOpenPreview = false,
      ),
      AiOcrTab(client: widget.client),
      FilesLanTab(client: widget.client),
      SettingsTab(client: widget.client, onLogout: widget.onLogout),
    ];
    return Scaffold(
      appBar: AppBar(
        title: Row(
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(7),
              child: Image.asset('assets/logo.webp', width: 28, height: 28, fit: BoxFit.cover),
            ),
            const SizedBox(width: 10),
            const Text('脑度中枢', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
          ],
        ),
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
          NavigationDestination(icon: Icon(Icons.home_outlined), selectedIcon: Icon(Icons.home), label: '我的家'),
          NavigationDestination(icon: Icon(Icons.videocam_outlined), selectedIcon: Icon(Icons.videocam), label: '看门'),
          NavigationDestination(icon: Icon(Icons.auto_awesome_outlined), selectedIcon: Icon(Icons.auto_awesome), label: 'AI/OCR'),
          NavigationDestination(icon: Icon(Icons.folder_outlined), selectedIcon: Icon(Icons.folder), label: '文件/节点'),
          NavigationDestination(icon: Icon(Icons.settings_outlined), selectedIcon: Icon(Icons.settings), label: '设置'),
        ],
      ),
    );
  }
}

class HomeTab extends StatefulWidget {
  final ApiClient client;
  final ValueChanged<int> onJump;
  const HomeTab({super.key, required this.client, required this.onJump});
  @override
  State<HomeTab> createState() => _HomeTabState();
}

class _HomeTabState extends State<HomeTab> {
  Map<String, dynamic> _health = {};
  List<dynamic> _devices = [];
  List<dynamic> _events = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final h = await widget.client.getJson('/api/v1/health');
      final l = await widget.client.getJson('/api/v1/lan/devices');
      final e = await widget.client.getJson('/api/v1/events?limit=5');
      if (mounted) {
        setState(() {
          _health = h;
          _devices = (l['devices'] as List?) ?? [];
          _events = (e['events'] as List?) ?? [];
        });
      }
    } catch (_) {}
  }

  void _snack(String m) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m), duration: const Duration(seconds: 2)));
  }

  @override
  Widget build(BuildContext context) {
    final hw = (_health['hw'] as Map<String, dynamic>?) ?? {};
    final mem = (_health['memory'] as Map<String, dynamic>?) ?? {};
    final totMem = (mem['total_mb'] ?? 447) as num;
    final availMem = (mem['available_mb'] ?? 300) as num;
    final usedMem = (totMem - availMem).clamp(0, totMem);
    final armed = _health['armed'] != false;
    final onDevs = _devices.where((d) => (d as Map)['online'] == true).length;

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
                      Expanded(
                        child: Text(
                          '${_health['device_name'] ?? '脑度中枢'} (${_health['ip'] ?? '-'})',
                          style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      Chip(
                        label: Text(armed ? '布防中' : '已暂停', style: const TextStyle(fontSize: 11.5)),
                        visualDensity: VisualDensity.compact,
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 14,
                    runSpacing: 6,
                    children: [
                      Text('帧率：${_health['fps'] ?? 0} FPS', style: const TextStyle(fontSize: 12.5, color: Colors.grey)),
                      Text('温度：${hw['cpu_temp_c'] ?? '-'} °C', style: const TextStyle(fontSize: 12.5, color: Colors.grey)),
                      Text('内存：${usedMem.toInt()}/${totMem.toInt()} MB', style: const TextStyle(fontSize: 12.5, color: Colors.grey)),
                      Text('剩余：${_health['disk_free_gb'] ?? '-'} GB', style: const TextStyle(fontSize: 12.5, color: Colors.grey)),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Text('天气：${_health['weather']?['summary'] ?? '获取中'}  ·  设备：$onDevs/${_devices.length} 在线', style: const TextStyle(fontSize: 12.5)),
                  const SizedBox(height: 12),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      FilledButton.tonalIcon(
                        onPressed: () async {
                          await widget.client.putJson('/api/v1/audio/mode', {
                            'audio_mode': _health['audio_mode'] ?? 'silent',
                            'armed': !armed,
                          });
                          _load();
                        },
                        icon: Icon(armed ? Icons.shield : Icons.shield_outlined, size: 18),
                        label: Text(armed ? '暂停布防' : '开启布防'),
                      ),
                      OutlinedButton.icon(
                        onPressed: () async {
                          await widget.client.putJson('/api/v1/audio/mode', {
                            'audio_mode': _health['audio_mode'] ?? 'silent',
                            'screen_mode': 'screensaver',
                          });
                          _snack('已切至屏保（四向滑动解锁）');
                        },
                        icon: const Icon(Icons.access_time, size: 17),
                        label: const Text('屏保'),
                      ),
                      OutlinedButton.icon(
                        onPressed: () async {
                          await widget.client.putJson('/api/v1/audio/mode', {
                            'audio_mode': _health['audio_mode'] ?? 'silent',
                            'screen_mode': 'off',
                          });
                          _snack('已熄屏（双击唤醒）');
                        },
                        icon: const Icon(Icons.bedtime_outlined, size: 17),
                        label: const Text('熄屏'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: Card(
                  child: InkWell(
                    borderRadius: BorderRadius.circular(14),
                    onTap: () => widget.onJump(1),
                    child: const Padding(
                      padding: EdgeInsets.all(14),
                      child: Row(
                        children: [
                          Icon(Icons.videocam, color: Color(0xFF2563EB)),
                          SizedBox(width: 10),
                          Expanded(child: Text('门口看护', style: TextStyle(fontWeight: FontWeight.bold))),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Card(
                  child: InkWell(
                    borderRadius: BorderRadius.circular(14),
                    onTap: () => widget.onJump(2),
                    child: const Padding(
                      padding: EdgeInsets.all(14),
                      child: Row(
                        children: [
                          Icon(Icons.auto_awesome, color: Color(0xFF7C3AED)),
                          SizedBox(width: 10),
                          Expanded(child: Text('AI / 文档', style: TextStyle(fontWeight: FontWeight.bold))),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          const Text('最近门口动态', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
          const SizedBox(height: 8),
          if (_events.isEmpty)
            const Card(child: Padding(padding: EdgeInsets.all(20), child: Center(child: Text('暂无门口记录', style: TextStyle(color: Colors.grey))))),
          ..._events.map((raw) {
            final e = raw as Map<String, dynamic>;
            final ts = DateTime.fromMillisecondsSinceEpoch(((e['ts'] ?? 0) as num).toInt() * 1000);
            final timeStr = '${ts.month}/${ts.day} ${ts.hour.toString().padLeft(2, '0')}:${ts.minute.toString().padLeft(2, '0')}';
            return Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: ListTile(
                title: Text('${e['behavior'] ?? e['event_type']}', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14)),
                subtitle: Text('${e['summary'] ?? ''}', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12.5)),
                trailing: Text(timeStr, style: const TextStyle(fontSize: 11.5, color: Colors.grey)),
                onTap: () => widget.onJump(1),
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
  final bool autoPreview;
  final VoidCallback onAutoPreviewConsumed;
  const DoorGuardTab({super.key, required this.client, this.autoPreview = false, required this.onAutoPreviewConsumed});
  @override
  State<DoorGuardTab> createState() => _DoorGuardTabState();
}

class _DoorGuardTabState extends State<DoorGuardTab> {
  Uint8List? _frame;
  Map<String, dynamic> _health = {};
  List<dynamic> _events = [];
  bool _hasDelPwd = false;
  Timer? _timer;
  bool _previewOn = false;
  bool _fetching = false;
  final _ttsCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
    if (widget.autoPreview) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        widget.onAutoPreviewConsumed();
        if (!_previewOn) _togglePreview();
      });
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final h = await widget.client.getJson('/api/v1/health');
      final ev = await widget.client.getJson('/api/v1/events?limit=30');
      if (mounted) {
        setState(() {
          _health = h;
          _events = (ev['events'] as List?) ?? [];
          _hasDelPwd = ev['has_delete_password'] == true;
        });
      }
    } catch (_) {}
  }

  void _togglePreview() {
    setState(() => _previewOn = !_previewOn);
    if (_previewOn) {
      _pollFrame();
      _timer = Timer.periodic(const Duration(milliseconds: 300), (_) => _pollFrame());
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

  void _snack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg), duration: const Duration(seconds: 2)));
  }

  Future<String?> _askPassword(String title) async {
    final ctrl = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(controller: ctrl, obscureText: true, autofocus: true, decoration: const InputDecoration(labelText: '文件密码锁', border: OutlineInputBorder())),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text), child: const Text('确认')),
        ],
      ),
    );
  }

  Future<void> _speakText(String txt) async {
    if (txt.trim().isEmpty) return;
    final r = await widget.client.postJson('/api/v1/tts/speak', {'text': txt.trim()});
    _snack(r['message']?.toString() ?? '已播报');
  }

  @override
  Widget build(BuildContext context) {
    final mode = (_health['audio_mode'] ?? 'silent').toString();
    final recording = _health['recording'] == true;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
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
                          const Text('点击开启门口实时画面', style: TextStyle(color: Colors.white70)),
                          const SizedBox(height: 12),
                          FilledButton.icon(onPressed: _togglePreview, icon: const Icon(Icons.play_arrow), label: const Text('实时预览')),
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
                label: Text(_previewOn ? '关闭预览' : '实时预览'),
              ),
              OutlinedButton.icon(
                onPressed: () async {
                  final next = _health['camera_flip'] != true;
                  final r = await widget.client.putJson('/api/v1/camera/flip', {'camera_flip': next});
                  _snack(r['message']?.toString() ?? (next ? '已切换为倒挂 180°' : '已恢复正向'));
                  _load();
                },
                icon: const Icon(Icons.screen_rotation, size: 18),
                label: Text(_health['camera_flip'] == true ? '倒挂 180°' : '正向'),
              ),
              FilledButton.tonalIcon(
                onPressed: () async {
                  final r = await widget.client.postJson('/api/v1/camera/snapshot');
                  _snack(r['ok'] == true ? '已抓拍' : '抓拍失败');
                  _load();
                },
                icon: const Icon(Icons.camera_alt, size: 18),
                label: const Text('抓拍'),
              ),
              FilledButton.tonalIcon(
                onPressed: () async {
                  if (recording) {
                    final r = await widget.client.postJson('/api/v1/camera/record/stop');
                    _snack(r['message']?.toString() ?? '录像已保存');
                  } else {
                    final r = await widget.client.postJson('/api/v1/camera/record/start', {'duration_sec': 1800, 'with_audio': true});
                    _snack(r['ok'] == true ? '开始录像（含声音）' : '启动失败');
                  }
                  _load();
                },
                icon: Icon(recording ? Icons.stop_circle : Icons.fiber_manual_record, size: 18, color: Colors.redAccent),
                label: Text(recording ? '停止录像' : '录像'),
              ),
              FilledButton.tonalIcon(
                onPressed: () async {
                  _snack('AI 识别中...');
                  final r = await widget.client.postJson('/api/v1/vision/analyze');
                  _snack('${r['behavior'] ?? '完成'}: ${r['summary'] ?? ''}');
                },
                icon: const Icon(Icons.psychology, size: 18),
                label: const Text('AI 识别'),
              ),
              OutlinedButton.icon(
                onPressed: () async {
                  await widget.client.postJson('/api/v1/audio/speak', {'text': 'warning'});
                  _snack('已发出警告音');
                },
                icon: const Icon(Icons.notifications_active, size: 18, color: Colors.redAccent),
                label: const Text('警告音'),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('声音与远程喊话', style: TextStyle(fontWeight: FontWeight.bold)),
                  const SizedBox(height: 10),
                  SegmentedButton<String>(
                    segments: const [
                      ButtonSegment(value: 'silent', label: Text('静音')),
                      ButtonSegment(value: 'smart', label: Text('智能威慑')),
                      ButtonSegment(value: 'manual', label: Text('手动外放')),
                    ],
                    selected: {mode},
                    onSelectionChanged: (s) async {
                      await widget.client.putJson('/api/v1/audio/mode', {'audio_mode': s.first});
                      _load();
                    },
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      ActionChip(label: const Text('快递放门口'), onPressed: () => _speakText('您好，快递请放门口就行，谢谢！')),
                      ActionChip(label: const Text('驱离警告'), onPressed: () => _speakText('您已进入监控区域，现场画面已录像保存。')),
                      ActionChip(label: const Text('安抚小孩'), onPressed: () => _speakText('宝贝别急，爸爸马上回来。')),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(child: TextField(controller: _ttsCtrl, decoration: const InputDecoration(hintText: '输入要播报的话...', isDense: true, border: OutlineInputBorder()))),
                      const SizedBox(width: 8),
                      FilledButton(
                        onPressed: () {
                          final t = _ttsCtrl.text.trim();
                          if (t.isNotEmpty) {
                            _ttsCtrl.clear();
                            _speakText(t);
                          }
                        },
                        child: const Text('播报'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          const Text('看护记录', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
          const SizedBox(height: 8),
          ..._events.map((raw) {
            final e = raw as Map<String, dynamic>;
            final locked = e['locked'] == 1;
            final snap = (e['snapshot_file'] ?? '').toString();
            final vid = (e['video_file'] ?? '').toString();
            return Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: ListTile(
                leading: snap.isNotEmpty
                    ? ClipRRect(
                        borderRadius: BorderRadius.circular(8),
                        child: Image.network(
                          widget.client.mediaUrl('/api/v1/media/snapshots/$snap'),
                          width: 56,
                          height: 42,
                          fit: BoxFit.cover,
                          errorBuilder: (_, __, ___) => const Icon(Icons.image_outlined),
                        ),
                      )
                    : const Icon(Icons.videocam_outlined),
                title: Text('${locked ? "🔒 " : ""}${e['behavior'] ?? e['event_type']}', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13.5)),
                subtitle: Text('${e['summary'] ?? ''}', maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12)),
                onTap: () {
                  if (snap.isNotEmpty) {
                    showDialog<void>(
                      context: context,
                      builder: (ctx) => Dialog(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Image.network(widget.client.mediaUrl('/api/v1/media/snapshots/$snap'), fit: BoxFit.contain),
                            Padding(
                              padding: const EdgeInsets.all(12),
                              child: Text(vid.isNotEmpty ? '已关联 H.264 录像：$vid（可在 Web 端或下载播放）' : '${e['summary'] ?? ''}', style: const TextStyle(fontSize: 12.5)),
                            ),
                          ],
                        ),
                      ),
                    );
                  }
                },
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    IconButton(
                      icon: Icon(locked ? Icons.lock : Icons.lock_open, size: 20, color: locked ? Colors.amber : Colors.grey),
                      onPressed: () async {
                        String pw = '';
                        if (locked && _hasDelPwd) {
                          final p = await _askPassword('输入密码锁解锁');
                          if (p == null || p.isEmpty) return;
                          pw = p;
                        }
                        final r = await widget.client.postJson('/api/v1/events/${e['id']}/lock', {'locked': !locked, 'password': pw});
                        if (r['ok'] == true) {
                          _snack(locked ? '已解锁' : '已加锁');
                          _load();
                        } else {
                          _snack(r['error']?.toString() ?? '操作失败');
                        }
                      },
                    ),
                    IconButton(
                      icon: const Icon(Icons.delete_outline, size: 20, color: Colors.redAccent),
                      onPressed: () async {
                        String pw = '';
                        if (_hasDelPwd) {
                          final p = await _askPassword('输入密码锁删除');
                          if (p == null || p.isEmpty) return;
                          pw = p;
                        }
                        final r = await widget.client.deleteJson('/api/v1/events/${e['id']}?password=${Uri.encodeComponent(pw)}');
                        if (r['ok'] == true) {
                          _snack('已删除');
                          _load();
                        } else {
                          _snack(r['error']?.toString() ?? '删除失败');
                        }
                      },
                    ),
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

class AiOcrTab extends StatefulWidget {
  final ApiClient client;
  const AiOcrTab({super.key, required this.client});
  @override
  State<AiOcrTab> createState() => _AiOcrTabState();
}

class _AiOcrTabState extends State<AiOcrTab> {
  int _sub = 0; // 0 = AI Assistant, 1 = OCR
  final _agentCtrl = TextEditingController();
  final List<(String, String)> _msgs = [];
  bool _aiBusy = false;

  String _ocrPreset = '';
  String _ocrText = '';
  bool _ocrBusy = false;
  List<dynamic> _ocrHist = [];

  @override
  void initState() {
    super.initState();
    _loadOcrHist();
  }

  Future<void> _loadOcrHist() async {
    try {
      final d = await widget.client.getJson('/api/v1/files?kind=ocr');
      if (mounted) setState(() => _ocrHist = (d['files'] as List?) ?? []);
    } catch (_) {}
  }

  Future<void> _sendAi(String text) async {
    if (text.trim().isEmpty || _aiBusy) return;
    setState(() {
      _msgs.add(('user', text.trim()));
      _aiBusy = true;
    });
    _agentCtrl.clear();
    try {
      final r = await widget.client.postJson('/api/v1/agent/run', {'message': text.trim()});
      final reply = (r['reply'] ?? r['error'] ?? '无回复').toString();
      if (mounted) setState(() => _msgs.add(('ai', reply)));
    } catch (e) {
      if (mounted) setState(() => _msgs.add(('ai', '请求失败：$e')));
    } finally {
      if (mounted) setState(() => _aiBusy = false);
    }
  }

  Future<void> _runOcr() async {
    if (_ocrBusy) return;
    setState(() => _ocrBusy = true);
    try {
      final r = await widget.client.postJson('/api/v1/ocr/scan', {'prompt': _ocrPreset, 'push_feishu': false});
      if (mounted) {
        setState(() => _ocrText = r['ok'] == true ? (r['text']?.toString() ?? '') : '识别失败：${r['error']}');
      }
      _loadOcrHist();
    } finally {
      if (mounted) setState(() => _ocrBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 10, 14, 6),
          child: SegmentedButton<int>(
            segments: const [
              ButtonSegment(value: 0, icon: Icon(Icons.smart_toy_outlined), label: Text('AI 助理')),
              ButtonSegment(value: 1, icon: Icon(Icons.document_scanner_outlined), label: Text('文档扫描')),
            ],
            selected: {_sub},
            onSelectionChanged: (s) => setState(() => _sub = s.first),
          ),
        ),
        Expanded(child: _sub == 0 ? _buildAi() : _buildOcr()),
      ],
    );
  }

  Widget _buildAi() {
    return Column(
      children: [
        Expanded(
          child: _msgs.isEmpty
              ? ListView(
                  padding: const EdgeInsets.all(20),
                  children: [
                    const SizedBox(height: 24),
                    const Center(child: Text('有什么我可以帮您的？', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold))),
                    const SizedBox(height: 16),
                    Wrap(
                      alignment: WrapAlignment.center,
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        ActionChip(label: const Text('查快递什么时候丢的'), onPressed: () => _sendAi('帮我查一下快递什么时候丢的，给我时间点')),
                        ActionChip(label: const Text('全屋一键巡检'), onPressed: () => _sendAi('执行全屋一键巡检，汇报门口、设备与存储状态')),
                        ActionChip(label: const Text('生成今日门口日报'), onPressed: () => _sendAi('生成今日门口事件日报并存到文件管理')),
                      ],
                    ),
                  ],
                )
              : ListView.builder(
                  padding: const EdgeInsets.all(14),
                  itemCount: _msgs.length,
                  itemBuilder: (_, i) {
                    final isMe = _msgs[i].$1 == 'user';
                    return Align(
                      alignment: isMe ? Alignment.centerRight : Alignment.centerLeft,
                      child: Container(
                        margin: const EdgeInsets.only(bottom: 10),
                        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                        constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * 0.8),
                        decoration: BoxDecoration(
                          color: isMe ? const Color(0xFF2563EB) : Theme.of(context).cardColor,
                          borderRadius: BorderRadius.circular(14),
                          border: isMe ? null : Border.all(color: Colors.grey.withOpacity(0.25)),
                        ),
                        child: SelectableText(_msgs[i].$2, style: TextStyle(color: isMe ? Colors.white : null, fontSize: 13.5)),
                      ),
                    );
                  },
                ),
        ),
        Padding(
          padding: const EdgeInsets.all(12),
          child: Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _agentCtrl,
                  onSubmitted: _sendAi,
                  decoration: const InputDecoration(hintText: '问 AI 助理...', isDense: true, border: OutlineInputBorder()),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton(
                onPressed: _aiBusy ? null : () => _sendAi(_agentCtrl.text),
                child: _aiBusy ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white)) : const Text('发送'),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildOcr() {
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DropdownButtonFormField<String>(
                  value: _ocrPreset,
                  decoration: const InputDecoration(labelText: '识别场景', isDense: true, border: OutlineInputBorder()),
                  items: const [
                    DropdownMenuItem(value: '', child: Text('通用文档')),
                    DropdownMenuItem(value: '请提取快递单上的快递公司、运单号、收件人姓名和地址。', child: Text('快递单')),
                    DropdownMenuItem(value: '请提取发票抬头、开票日期、合计金额和税号。', child: Text('发票收据')),
                    DropdownMenuItem(value: '请精准识别题目文字并给出解题思路和答案。', child: Text('错题整理')),
                  ],
                  onChanged: (v) => setState(() => _ocrPreset = v ?? ''),
                ),
                const SizedBox(height: 10),
                FilledButton.icon(
                  onPressed: _ocrBusy ? null : _runOcr,
                  icon: const Icon(Icons.document_scanner),
                  label: Text(_ocrBusy ? '识别中...' : '拍照识别'),
                ),
                const SizedBox(height: 12),
                Container(
                  constraints: const BoxConstraints(minHeight: 120),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: Theme.of(context).scaffoldBackgroundColor,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: SelectableText(_ocrText.isEmpty ? '将文档、快递单或发票置于镜头前，点击「拍照识别」' : _ocrText, style: const TextStyle(fontSize: 13.5)),
                ),
                if (_ocrText.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton.icon(
                      onPressed: () {
                        Clipboard.setData(ClipboardData(text: _ocrText));
                        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已复制')));
                      },
                      icon: const Icon(Icons.copy, size: 16),
                      label: const Text('复制文本'),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        const Text('识别历史', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
        const SizedBox(height: 8),
        ..._ocrHist.take(15).map((raw) {
          final f = raw as Map<String, dynamic>;
          return Card(
            margin: const EdgeInsets.only(bottom: 8),
            child: ListTile(
              title: Text(f['name']?.toString() ?? '', style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
              subtitle: Text('${f['size_kb'] ?? 0} KB', style: const TextStyle(fontSize: 12)),
              trailing: IconButton(
                icon: const Icon(Icons.delete_outline, color: Colors.redAccent, size: 20),
                onPressed: () async {
                  await widget.client.postJson('/api/v1/files/delete', {
                    'files': [
                      {'kind': 'ocr', 'name': f['name']}
                    ]
                  });
                  _loadOcrHist();
                },
              ),
            ),
          );
        }),
      ],
    );
  }
}

class FilesLanTab extends StatefulWidget {
  final ApiClient client;
  const FilesLanTab({super.key, required this.client});
  @override
  State<FilesLanTab> createState() => _FilesLanTabState();
}

class _FilesLanTabState extends State<FilesLanTab> {
  int _sub = 0; // 0 = LAN, 1 = Files
  List<dynamic> _devices = [];
  List<dynamic> _files = [];
  String _fileLoc = 'all';
  String _fileKind = 'all';
  bool _hasDelPwd = false;

  @override
  void initState() {
    super.initState();
    _loadLan();
    _loadFiles();
  }

  Future<void> _loadLan() async {
    try {
      final l = await widget.client.getJson('/api/v1/lan/devices');
      if (mounted) setState(() => _devices = (l['devices'] as List?) ?? []);
    } catch (_) {}
  }

  Future<void> _loadFiles() async {
    try {
      final f = await widget.client.getJson('/api/v1/files?kind=$_fileKind&location=$_fileLoc');
      if (mounted) {
        setState(() {
          _files = (f['files'] as List?) ?? [];
          _hasDelPwd = f['has_delete_password'] == true;
        });
      }
    } catch (_) {}
  }

  void _snack(String m) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m), duration: const Duration(seconds: 2)));
  }

  String _actLabel(String a) {
    switch (a) {
      case 'wol':
        return '开机';
      case 'reboot':
        return '重启';
      case 'shutdown':
        return '关机';
      case 'lock_screen':
        return '锁屏';
      default:
        return a;
    }
  }

  Future<void> _addDeviceDialog() async {
    final nameCtrl = TextEditingController();
    final ipCtrl = TextEditingController();
    final macCtrl = TextEditingController();
    String type = 'pc';
    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setS) => AlertDialog(
          title: const Text('添加设备'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(controller: nameCtrl, decoration: const InputDecoration(labelText: '名称', border: OutlineInputBorder())),
                const SizedBox(height: 10),
                DropdownButtonFormField<String>(
                  value: type,
                  decoration: const InputDecoration(labelText: '类型', border: OutlineInputBorder()),
                  items: const [
                    DropdownMenuItem(value: 'pc', child: Text('电脑')),
                    DropdownMenuItem(value: 'nas', child: Text('NAS')),
                    DropdownMenuItem(value: 'tv', child: Text('电视')),
                    DropdownMenuItem(value: 'appliance', child: Text('家电')),
                    DropdownMenuItem(value: 'router', child: Text('路由器')),
                  ],
                  onChanged: (v) => setS(() => type = v ?? 'pc'),
                ),
                const SizedBox(height: 10),
                TextField(controller: ipCtrl, decoration: const InputDecoration(labelText: 'IP 地址', border: OutlineInputBorder())),
                if (type == 'pc') ...[
                  const SizedBox(height: 10),
                  TextField(controller: macCtrl, decoration: const InputDecoration(labelText: 'MAC 地址（远程开机）', border: OutlineInputBorder())),
                ],
              ],
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
            FilledButton(
              onPressed: () async {
                if (nameCtrl.text.trim().isEmpty || ipCtrl.text.trim().isEmpty) return;
                final cfg = await widget.client.getJson('/api/v1/config');
                final list = List<dynamic>.from((cfg['config']?['lan_devices'] as List?) ?? []);
                final ip = ipCtrl.text.trim();
                final parts = ip.split('.');
                final bcast = parts.length == 4 ? '${parts[0]}.${parts[1]}.${parts[2]}.255' : '255.255.255.255';
                list.add({
                  'id': 'dev_${DateTime.now().millisecondsSinceEpoch}',
                  'name': nameCtrl.text.trim(),
                  'type': type,
                  'ip': ip,
                  'mac': macCtrl.text.trim(),
                  'broadcast': bcast,
                  'actions': type == 'pc' ? ['wol'] : [],
                });
                await widget.client.putJson('/api/v1/config/lan_devices', list);
                if (ctx.mounted) Navigator.pop(ctx);
                _loadLan();
              },
              child: const Text('添加'),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 10, 14, 6),
          child: SegmentedButton<int>(
            segments: const [
              ButtonSegment(value: 0, icon: Icon(Icons.devices_outlined), label: Text('全屋节点')),
              ButtonSegment(value: 1, icon: Icon(Icons.folder_outlined), label: Text('文件管理')),
            ],
            selected: {_sub},
            onSelectionChanged: (s) => setState(() => _sub = s.first),
          ),
        ),
        Expanded(child: _sub == 0 ? _buildLan() : _buildFiles()),
      ],
    );
  }

  Widget _buildLan() {
    return RefreshIndicator(
      onRefresh: _loadLan,
      child: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Row(
            children: [
              const Text('设备列表', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
              const Spacer(),
              TextButton(
                onPressed: () async {
                  await widget.client.postJson('/api/v1/lan/scan');
                  _loadLan();
                },
                child: const Text('刷新'),
              ),
              FilledButton.tonal(onPressed: _addDeviceDialog, child: const Text('+ 添加')),
            ],
          ),
          const SizedBox(height: 8),
          if (_devices.isEmpty)
            const Card(child: Padding(padding: EdgeInsets.all(24), child: Center(child: Text('暂无设备，点击「+ 添加」', style: TextStyle(color: Colors.grey))))),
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
                        children: acts
                            .map((a) => OutlinedButton(
                                  onPressed: () async {
                                    final r = await widget.client.postJson('/api/v1/devices/${dev['id']}/action', {'action': a.toString()});
                                    _snack(r['message']?.toString() ?? r['error']?.toString() ?? '完成');
                                  },
                                  child: Text(_actLabel(a.toString())),
                                ))
                            .toList(),
                      ),
                    ],
                  ],
                ),
              ),
            );
          }),
        ],
      ),
    );
  }

  Widget _buildFiles() {
    return RefreshIndicator(
      onRefresh: _loadFiles,
      child: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Wrap(
            spacing: 6,
            children: [
              for (final item in const [('all', '全部位置'), ('emmc', '机身'), ('sdcard', 'SD卡'), ('nas', 'NAS')])
                ChoiceChip(
                  label: Text(item.$2),
                  selected: _fileLoc == item.$1,
                  onSelected: (_) {
                    setState(() => _fileLoc = item.$1);
                    _loadFiles();
                  },
                ),
            ],
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            children: [
              for (final item in const [('all', '全部'), ('videos', '录像'), ('snapshots', '抓拍'), ('audio', '录音'), ('ocr', '文档')])
                FilterChip(
                  label: Text(item.$2),
                  selected: _fileKind == item.$1,
                  onSelected: (_) {
                    setState(() => _fileKind = item.$1);
                    _loadFiles();
                  },
                ),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              OutlinedButton(
                onPressed: () async {
                  final r = await widget.client.postJson('/api/v1/storage/sync-sd');
                  _snack(r['message']?.toString() ?? r['error']?.toString() ?? '完成');
                },
                child: const Text('同步至 SD 卡'),
              ),
              const SizedBox(width: 8),
              FilledButton.tonal(
                onPressed: () async {
                  final r = await widget.client.postJson('/api/v1/storage/sync');
                  _snack(r['message']?.toString() ?? r['error']?.toString() ?? '完成');
                },
                child: const Text('同步至 NAS'),
              ),
            ],
          ),
          const SizedBox(height: 10),
          if (_files.isEmpty)
            const Card(child: Padding(padding: EdgeInsets.all(24), child: Center(child: Text('暂无文件', style: TextStyle(color: Colors.grey))))),
          ..._files.map((raw) {
            final f = raw as Map<String, dynamic>;
            final locked = f['locked'] == true;
            return Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: ListTile(
                title: Text('${locked ? "🔒 " : ""}${f['name'] ?? ''}', style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
                subtitle: Text('${f['location'] ?? 'emmc'} · ${f['size_kb'] ?? 0} KB', style: const TextStyle(fontSize: 12)),
                trailing: locked
                    ? TextButton(
                        onPressed: () async {
                          String pw = '';
                          if (_hasDelPwd) {
                            final ctrl = TextEditingController();
                            final res = await showDialog<String>(
                              context: context,
                              builder: (ctx) => AlertDialog(
                                title: const Text('输入文件密码锁'),
                                content: TextField(controller: ctrl, obscureText: true, decoration: const InputDecoration(border: OutlineInputBorder())),
                                actions: [
                                  TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
                                  FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text), child: const Text('解锁')),
                                ],
                              ),
                            );
                            if (res == null || res.isEmpty) return;
                            pw = res;
                          }
                          final r = await widget.client.postJson('/api/v1/files/unlock', {'kind': f['kind'], 'name': f['name'], 'password': pw});
                          _snack(r['ok'] == true ? '已解锁' : (r['error']?.toString() ?? '解锁失败'));
                          _loadFiles();
                        },
                        child: const Text('解锁'),
                      )
                    : IconButton(
                        icon: const Icon(Icons.delete_outline, color: Colors.redAccent, size: 20),
                        onPressed: () async {
                          await widget.client.postJson('/api/v1/files/delete', {
                            'files': [
                              {'kind': f['kind'], 'name': f['name']}
                            ]
                          });
                          _snack('已删除');
                          _loadFiles();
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

class SettingsTab extends StatefulWidget {
  final ApiClient client;
  final VoidCallback onLogout;
  const SettingsTab({super.key, required this.client, required this.onLogout});
  @override
  State<SettingsTab> createState() => _SettingsTabState();
}

class _SettingsTabState extends State<SettingsTab> {
  final _keyCtrl = TextEditingController();
  final _webdavCtrl = TextEditingController();
  final _webdavUserCtrl = TextEditingController();
  final _webdavPwdCtrl = TextEditingController();
  double _brightness = 60;
  String _tsInfo = '检测中...';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final cfgRes = await widget.client.getJson('/api/v1/config');
      final sys = await widget.client.getJson('/api/v1/system/info');
      final cfg = (cfgRes['config'] as Map<String, dynamic>?) ?? {};
      _webdavCtrl.text = cfg['storage']?['webdav_url']?.toString() ?? '';
      _webdavUserCtrl.text = cfg['storage']?['webdav_user']?.toString() ?? '';
      if (mounted) {
        setState(() {
          _brightness = ((cfg['screen_brightness'] ?? 60) as num).toDouble().clamp(0, 100);
          _tsInfo = sys['tailscale_online'] == true ? '已连接 (${sys['tailscale_ip']})' : '未登录（请在 Web 端扫码登录）';
        });
      }
    } catch (_) {}
  }

  void _snack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg), duration: const Duration(seconds: 2)));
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
                const Text('屏幕与电源', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
                const SizedBox(height: 6),
                Text('亮度：${_brightness.toInt()}%', style: const TextStyle(fontSize: 13)),
                Slider(
                  value: _brightness,
                  min: 0,
                  max: 100,
                  onChanged: (v) => setState(() => _brightness = v),
                  onChangeEnd: (v) async {
                    await widget.client.postJson('/api/v1/system/brightness', {'brightness': v.toInt()});
                    _snack('亮度已设为 ${v.toInt()}%');
                  },
                ),
                const Text('屏保四向滑动解锁 · 熄屏双击唤醒', style: TextStyle(fontSize: 12, color: Colors.grey)),
                const SizedBox(height: 10),
                Wrap(
                  spacing: 8,
                  children: [
                    OutlinedButton(
                      onPressed: () async {
                        await widget.client.putJson('/api/v1/audio/mode', {'audio_mode': 'silent', 'screen_mode': 'screensaver'});
                        _snack('已切至屏保');
                      },
                      child: const Text('屏保'),
                    ),
                    OutlinedButton(
                      onPressed: () async {
                        await widget.client.putJson('/api/v1/audio/mode', {'audio_mode': 'silent', 'screen_mode': 'off'});
                        _snack('已熄屏');
                      },
                      child: const Text('熄屏'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('远程组网与快捷配置', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
                const SizedBox(height: 8),
                Text('Tailscale：$_tsInfo', style: const TextStyle(fontSize: 13)),
                const SizedBox(height: 12),
                TextField(controller: _keyCtrl, obscureText: true, decoration: const InputDecoration(labelText: 'MAP 模型 API Key（留空不改）', border: OutlineInputBorder(), isDense: true)),
                const SizedBox(height: 10),
                TextField(controller: _webdavCtrl, decoration: const InputDecoration(labelText: 'NAS WebDAV 地址', border: OutlineInputBorder(), isDense: true)),
                const SizedBox(height: 10),
                TextField(controller: _webdavUserCtrl, decoration: const InputDecoration(labelText: 'NAS 用户名', border: OutlineInputBorder(), isDense: true)),
                const SizedBox(height: 10),
                TextField(controller: _webdavPwdCtrl, obscureText: true, decoration: const InputDecoration(labelText: 'NAS 密码（留空不改）', border: OutlineInputBorder(), isDense: true)),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton(
                      onPressed: () async {
                        if (_keyCtrl.text.trim().isNotEmpty) {
                          await widget.client.putJson('/api/v1/config/secrets', {'provider_id': 'mb_vision', 'api_key': _keyCtrl.text.trim()});
                          _keyCtrl.clear();
                        }
                        if (_webdavCtrl.text.trim().isNotEmpty) {
                          await widget.client.putJson('/api/v1/config/storage', {
                            'nas_type': 'webdav',
                            'webdav_url': _webdavCtrl.text.trim(),
                            'webdav_user': _webdavUserCtrl.text.trim(),
                          });
                        }
                        if (_webdavPwdCtrl.text.isNotEmpty) {
                          await widget.client.putJson('/api/v1/config/secrets', {'webdav_password': _webdavPwdCtrl.text});
                          _webdavPwdCtrl.clear();
                        }
                        _snack('配置已保存');
                      },
                      child: const Text('保存配置'),
                    ),
                    OutlinedButton(
                      onPressed: () async {
                        final r = await widget.client.postJson('/api/v1/system/free-mem');
                        _snack(r['message']?.toString() ?? '已清理内存');
                      },
                      child: const Text('清理内存'),
                    ),
                    OutlinedButton(
                      onPressed: () async {
                        final r = await widget.client.postJson('/api/v1/system/sync-time');
                        _snack(r['message']?.toString() ?? '已校时');
                      },
                      child: const Text('在线校时'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        OutlinedButton.icon(
          onPressed: widget.onLogout,
          icon: const Icon(Icons.logout, color: Colors.redAccent),
          label: const Text('退出登录', style: TextStyle(color: Colors.redAccent)),
        ),
      ],
    );
  }
}
