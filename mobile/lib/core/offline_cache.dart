import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

/// The last answers the server gave, kept on the phone so the app still shows jobs, saved jobs and the profile
/// when the connection drops. Small on purpose (web storage is ~5MB): the newest [maxEntries] answers, none bigger
/// than [maxBytes].
abstract class ResponseCache {
  Future<CachedBody?> read(String key);
  Future<void> write(String key, String body, {required bool private});

  /// On logout: forget everything that belonged to the account.
  Future<void> clearPrivate();
}

class CachedBody {
  const CachedBody(this.body, this.savedAt);

  final String body;
  final DateTime savedAt;
}

class PrefsCache implements ResponseCache {
  static const _prefix = 'laqeet.cache.', _index = 'laqeet.cache.index';
  static const maxEntries = 30, maxBytes = 150 * 1024;

  @override
  Future<CachedBody?> read(String key) async {
    try {
      final raw = (await SharedPreferences.getInstance()).getString(_prefix + key);
      if (raw == null) return null;
      final j = jsonDecode(raw) as Map<String, dynamic>;
      return CachedBody(j['b'] as String, DateTime.parse(j['t'] as String));
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> write(String key, String body, {required bool private}) async {
    if (body.length > maxBytes) return;
    try {
      final prefs = await SharedPreferences.getInstance();
      final index = (prefs.getStringList(_index) ?? [])..removeWhere((e) => e.substring(2) == key);
      index.add('${private ? 'p' : 'o'}:$key');
      while (index.length > maxEntries) {
        await prefs.remove(_prefix + index.removeAt(0).substring(2));
      }
      await prefs.setString(_prefix + key, jsonEncode({'t': DateTime.now().toUtc().toIso8601String(), 'b': body}));
      await prefs.setStringList(_index, index);
    } catch (_) {}
  }

  @override
  Future<void> clearPrivate() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final index = prefs.getStringList(_index) ?? [];
      for (final e in index.where((e) => e.startsWith('p:'))) {
        await prefs.remove(_prefix + e.substring(2));
      }
      await prefs.setStringList(_index, index.where((e) => !e.startsWith('p:')).toList());
    } catch (_) {}
  }
}

/// For tests.
class MemoryCache implements ResponseCache {
  final Map<String, (CachedBody, bool)> items = {};

  @override
  Future<CachedBody?> read(String key) async => items[key]?.$1;

  @override
  Future<void> write(String key, String body, {required bool private}) async =>
      items[key] = (CachedBody(body, DateTime.now().toUtc()), private);

  @override
  Future<void> clearPrivate() async => items.removeWhere((_, v) => v.$2);
}
