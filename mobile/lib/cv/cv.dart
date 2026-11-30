import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

/// The person's CV. Kept on this phone only (never sent to the server): it holds a phone number and a history.
class Cv {
  const Cv({
    this.name = '',
    this.headline = '',
    this.phone = '',
    this.email = '',
    this.city = '',
    this.summary = '',
    this.education = '',
    this.experience = '',
    this.skills = '',
    this.languages = '',
    this.courses = '',
  });

  final String name, headline, phone, email, city, summary, education, experience, skills, languages, courses;

  bool get isEmpty => name.trim().isEmpty && phone.trim().isEmpty && experience.trim().isEmpty && education.trim().isEmpty;

  /// Lines of a multi-line field, without blanks or leading dashes/bullets.
  static List<String> lines(String text) => text
      .split('\n')
      .map((l) => l.replaceFirst(RegExp(r'^\s*[-•*·]\s*'), '').trim())
      .where((l) => l.isNotEmpty)
      .toList();

  static List<String> items(String text) =>
      text.split(RegExp(r'[،,\n]')).map((s) => s.trim()).where((s) => s.isNotEmpty).toList();

  Map<String, String> toJson() => {
        'name': name, 'headline': headline, 'phone': phone, 'email': email, 'city': city, 'summary': summary,
        'education': education, 'experience': experience, 'skills': skills, 'languages': languages, 'courses': courses,
      };

  factory Cv.fromJson(Map<String, dynamic> j) {
    String g(String k) => (j[k] as String?) ?? '';
    return Cv(
      name: g('name'), headline: g('headline'), phone: g('phone'), email: g('email'), city: g('city'),
      summary: g('summary'), education: g('education'), experience: g('experience'), skills: g('skills'),
      languages: g('languages'), courses: g('courses'),
    );
  }

  Cv copyWith(Map<String, String> changes) => Cv.fromJson({...toJson(), ...changes});
}

class CvStore {
  static const _key = 'laqeet.cv';

  static Future<Cv?> load() async {
    try {
      final raw = (await SharedPreferences.getInstance()).getString(_key);
      return raw == null ? null : Cv.fromJson(jsonDecode(raw) as Map<String, dynamic>);
    } catch (_) {
      return null;
    }
  }

  static Future<void> save(Cv cv) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_key, jsonEncode(cv.toJson()));
  }

  static Future<void> clear() async => (await SharedPreferences.getInstance()).remove(_key);
}
