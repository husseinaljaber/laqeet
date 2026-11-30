import 'dart:convert';

import '../models/models.dart';
import '../employer/employer_posts.dart';
import '../models/pulse.dart';

import 'api_client.dart';

/// Every call the app makes, typed. Screens use this, never raw URLs.
class Repository {
  Repository(this.api);

  final ApiClient api;

  /// Keep the account on the phone whenever the server sends it, so the app opens without a connection.
  Map<String, dynamic> _keepUser(Map<String, dynamic> user) {
    api.cache?.write('/api/v1/me', jsonEncode(user), private: true);
    return user;
  }

  Map<String, dynamic> _keepSession(Map<String, dynamic> session) {
    if (session['user'] is Map<String, dynamic>) _keepUser(session['user'] as Map<String, dynamic>);
    return session;
  }

  // ------------------------------------------------------------ catalog
  Future<AppConfig> config() async => AppConfig.fromJson(await api.get('/api/v1/config', offline: true) as Map<String, dynamic>);

  // ------------------------------------------------------------ auth
  Future<Map<String, dynamic>> register({
    required String firstName,
    required String lastName,
    required String gender,
    required String email,
    required String password,
    required bool acceptedTerms,
  }) async =>
      _keepSession(await api.post('/api/v1/auth/register', body: {
        'first_name': firstName,
        'last_name': lastName,
        'gender': gender,
        'email': email,
        'password': password,
        'accepted_terms': acceptedTerms,
        'source': 'app',
      }) as Map<String, dynamic>);

  Future<Map<String, dynamic>> login(String email, String password) async =>
      _keepSession(await api.post('/api/v1/auth/login', body: {'email': email, 'password': password}) as Map<String, dynamic>);

  Future<void> logout(String refreshToken) => api.post('/api/v1/auth/logout', body: {'refresh_token': refreshToken});

  Future<User> verifyEmail(String code) async =>
      User.fromJson(_keepUser(await api.post('/api/v1/auth/verify-email', body: {'code': code}, auth: true) as Map<String, dynamic>));

  Future<void> resendVerification() => api.post('/api/v1/auth/resend-verification', auth: true);

  Future<void> forgotPassword(String email) => api.post('/api/v1/auth/forgot-password', body: {'email': email});

  Future<Map<String, dynamic>> resetPassword(String email, String code, String newPassword) async =>
      _keepSession(await api.post('/api/v1/auth/reset-password',
          body: {'email': email, 'code': code, 'new_password': newPassword}) as Map<String, dynamic>);

  // ------------------------------------------------------------ me
  Future<User> me() async => User.fromJson(await api.get('/api/v1/me', auth: true, offline: true) as Map<String, dynamic>);

  Future<User> updateMe(Map<String, dynamic> body) async =>
      User.fromJson(_keepUser(await api.patch('/api/v1/me', body: body) as Map<String, dynamic>));

  Future<Map<String, dynamic>> changePassword(String current, String next) async =>
      _keepSession(await api.post('/api/v1/me/password', body: {'current_password': current, 'new_password': next}, auth: true)
          as Map<String, dynamic>);

  Future<void> deleteAccount(String password) => api.post('/api/v1/me/delete', body: {'password': password}, auth: true);

  // ------------------------------------------------------------ jobs
  Future<JobPage> jobs({
    String? query,
    String? education,
    bool lower = false,
    String? city,
    String country = 'sy',
    String? sector,
    String? field,
    bool recent = false,
    int offset = 0,
    int limit = 20,
  }) async =>
      JobPage.fromJson(await api.get('/api/jobs', query: {
        'q': query,
        'edu': education,
        'lower': lower ? 'true' : null,
        'city': city,
        'country': country,
        'sector': sector,
        'field': field,
        'sort': recent ? 'recent' : null,
        'smart': query != null ? '1' : null, // read the words like speech: «محاسب بدمشق دوام جزئي»
        'offset': '$offset',
        'limit': '$limit',
      }, offline: true) as Map<String, dynamic>);

  Future<Job> job(int id) async => Job.fromJson(await api.get('/api/jobs/$id', offline: true) as Map<String, dynamic>);

  /// Short suggestions while typing («محا» → محاسب، محامي…).
  Future<List<String>> suggest(String q) async {
    final data = await api.get('/api/suggest', query: {'q': q, 'limit': '6', 'short': '1'}) as Map<String, dynamic>;
    return (data['suggestions'] as List? ?? const []).whereType<Map>().map((m) => '${m['text']}').toList();
  }

  /// «وظائف مشابهة»: same field and country, same city and title words first.
  Future<List<Job>> similar(int id) async {
    final data = await api.get('/api/jobs/$id/similar', offline: true) as Map<String, dynamic>;
    return (data['jobs'] as List? ?? const []).whereType<Map<String, dynamic>>().map(Job.fromJson).toList();
  }

  /// «نبض السوق» for a country, or one city in it.
  Future<Pulse> pulse({String country = 'sy', String? city}) async =>
      Pulse.fromJson(await api.get('/api/pulse', query: {'country': country, 'city': city}, offline: true) as Map<String, dynamic>);

  Future<void> report(int id, String reason) => api.post('/api/jobs/$id/report', body: {'reason': reason});

  // ------------------------------------------------------------ saved jobs
  Future<List<SavedItem>> saved() async {
    final data = await api.get('/api/v1/me/jobs', auth: true, offline: true) as Map<String, dynamic>;
    return (data['items'] as List? ?? const []).whereType<Map<String, dynamic>>().map(SavedItem.fromJson).toList();
  }

  Future<void> setStage(int jobId, String stage, {String? note}) =>
      api.put('/api/v1/me/jobs/$jobId', body: {'stage': stage, 'note': ?note});

  Future<void> unsave(int jobId) => api.delete('/api/v1/me/jobs/$jobId');

  // ------------------------------------------------------------ alerts
  Future<AlertSettings> alerts() async =>
      AlertSettings.fromJson(await api.get('/api/v1/me/alerts', auth: true) as Map<String, dynamic>);

  Future<AlertSettings> saveAlerts({String? mode, int? dailyHour}) async => AlertSettings.fromJson(
      await api.put('/api/v1/me/alerts', body: {'mode': ?mode, 'daily_hour': ?dailyHour}) as Map<String, dynamic>);

  Future<void> addDevice(String token, String platform) =>
      api.post('/api/v1/me/devices', body: {'token': token, 'platform': platform}, auth: true);

  Future<void> removeDevice(String token) => api.post('/api/v1/me/devices/remove', body: {'token': token}, auth: true);

  Future<String> telegramLink() async =>
      ((await api.post('/api/v1/me/telegram/link', auth: true)) as Map<String, dynamic>)['url'] as String;

  Future<void> unlinkTelegram() => api.delete('/api/v1/me/telegram');

  // ------------------------------------------------------------ employers (no account: a private code per job)
  /// Post a job; it waits for review. Returns the private code that manages it.
  Future<String> postJob(Map<String, dynamic> body) async =>
      ((await api.post('/api/employer/jobs', body: body)) as Map<String, dynamic>)['manage_token'] as String;

  Future<PostStatus> postStatus(String token) async =>
      PostStatus.fromJson(await api.get('/api/employer/manage/${Uri.encodeComponent(token)}') as Map<String, dynamic>);

  Future<void> closePost(String token) => api.post('/api/employer/manage/${Uri.encodeComponent(token)}/close');

  /// Anonymous counter (no account data): «قدّم» pressed, by method and source.
  Future<void> countApply(String method, String? source) async {
    try {
      await api.post('/api/e', body: {'e': 'apply', 'k': method, 's': source ?? ''});
    } catch (_) {}
  }
}
