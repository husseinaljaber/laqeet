import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

/// A job this phone posted. The token is the only key to it (no account needed), so it is kept here.
class MyPost {
  const MyPost({required this.token, required this.title, required this.employer, required this.created});

  final String token, title, employer, created;

  Map<String, String> toJson() => {'token': token, 'title': title, 'employer': employer, 'created': created};

  factory MyPost.fromJson(Map<String, dynamic> j) => MyPost(
      token: '${j['token']}', title: '${j['title'] ?? ''}', employer: '${j['employer'] ?? ''}', created: '${j['created'] ?? ''}');
}

/// Where a posted job is: waiting for review, live, or closed.
class PostStatus {
  PostStatus.fromJson(Map<String, dynamic> j)
      : id = (j['id'] as num?)?.toInt() ?? 0,
        status = '${j['status'] ?? ''}',
        closedAt = j['closed_at'] as String?;

  final int id;
  final String status;
  final String? closedAt;

  bool get live => status == 'live' && closedAt == null;
  bool get closed => closedAt != null || status == 'expired';

  String get label => closed
      ? 'مسكّر'
      : switch (status) {
          'live' => 'منشور ✓',
          'review' => 'عم نراجعه',
          'rejected' => 'ما انقبل',
          _ => status,
        };
}

class MyPostsStore {
  static const _key = 'laqeet.my_posts';

  static Future<List<MyPost>> load() async {
    try {
      final raw = (await SharedPreferences.getInstance()).getString(_key);
      if (raw == null) return [];
      return (jsonDecode(raw) as List).whereType<Map<String, dynamic>>().map(MyPost.fromJson).toList();
    } catch (_) {
      return [];
    }
  }

  static Future<void> add(MyPost p) async {
    final all = [p, ...(await load()).where((x) => x.token != p.token)].take(30).toList();
    await (await SharedPreferences.getInstance()).setString(_key, jsonEncode(all.map((x) => x.toJson()).toList()));
  }

  static Future<void> remove(String token) async {
    final all = (await load()).where((x) => x.token != token).toList();
    await (await SharedPreferences.getInstance()).setString(_key, jsonEncode(all.map((x) => x.toJson()).toList()));
  }
}
