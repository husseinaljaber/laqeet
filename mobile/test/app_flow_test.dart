import 'package:flutter_test/flutter_test.dart';
import 'package:laqeet/core/api_client.dart';
import 'package:laqeet/core/repository.dart';
import 'package:laqeet/core/token_store.dart';
import 'package:laqeet/main.dart';
import 'package:laqeet/state/session.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_push.dart';
import 'fake_server.dart';

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  Future<(FakeServer, Session)> boot(WidgetTester tester, {FakePush? push}) async {
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 2.5;
    addTearDown(tester.view.reset);
    final server = FakeServer();
    final tokens = MemoryTokenStore();
    final session = Session(
        repo: Repository(ApiClient(tokens: tokens, httpClient: server.client, baseUrl: 'http://x')), tokens: tokens, push: push);
    await tester.pumpWidget(LaqeetApp(session: session, theme: ThemeController()));
    await session.start();
    await tester.pumpAndSettle();
    return (server, session);
  }

  Future<void> tapText(WidgetTester tester, String text) async {
    if (find.text(text).evaluate().isEmpty) {
      // further down a long list: scroll until it is built
      await tester.scrollUntilVisible(find.text(text), 200, scrollable: find.byType(Scrollable).last);
    }
    final f = find.text(text).last;
    await tester.ensureVisible(f);
    await tester.pumpAndSettle();
    await tester.tap(f);
    await tester.pumpAndSettle();
  }

  testWidgets('sign up → verify → profile → personalised jobs → save → account', (tester) async {
    final (server, session) = await boot(tester);
    expect(find.text('اعمل حساب مجاني'), findsOneWidget);

    await tapText(tester, 'اعمل حساب مجاني');
    // Empty submit shows every problem at once.
    await tapText(tester, 'اعمل الحساب');
    expect(find.text('اكتب الاسم'), findsOneWidget);
    expect(find.text('اختار الجنس'), findsOneWidget);
    expect(find.text('لازم توافق لتكمل'), findsOneWidget);
    expect(server.requests.where((r) => r.contains('register')), isEmpty);

    final fields = find.byType(TextFormField);
    await tester.enterText(fields.at(0), 'سارة');
    await tester.enterText(fields.at(1), 'الأحمد');
    await tester.enterText(fields.at(2), 'sara@example.com');
    await tester.enterText(fields.at(3), 'Yasmin-2026');
    await tester.enterText(fields.at(4), 'Yasmin-2026');
    await tapText(tester, 'أنثى');
    await tester.tap(find.byType(Checkbox));
    await tapText(tester, 'اعمل الحساب');

    expect(find.text('أكّد إيميلك'), findsOneWidget);
    expect(find.textContaining('sara@example.com', findRichText: true), findsOneWidget);
    await tester.enterText(find.byType(TextField), '111111');
    await tester.pumpAndSettle();
    expect(find.text('الكود غلط'), findsOneWidget);
    await tester.enterText(find.byType(TextField), '123456');
    await tester.pumpAndSettle();

    expect(find.text('أهلين سارة!'), findsOneWidget);
    // Several degrees and cities, nothing required.
    await tapText(tester, 'بكالوريا');
    await tapText(tester, 'جامعة');
    await tapText(tester, 'دمشق');
    await tapText(tester, 'حلب');
    await tapText(tester, 'فرجيني الوظائف');
    final prof = server.users['sara@example.com']!['public']['profile'] as Map;
    expect(prof['educations'], ['secondary', 'bachelor']);
    expect(prof['cities'], ['دمشق', 'حلب']);
    expect(server.lastJobsQuery['edu'], 'secondary,bachelor');
    expect(server.lastJobsQuery['city'], 'دمشق,حلب');

    expect(session.status, SessionStatus.ready);
    expect(find.text('مناسبة إلك'), findsOneWidget);
    expect(find.textContaining('على قد شهادتك بمدنك'), findsOneWidget);
    expect(find.text('محاسب 1'), findsOneWidget);
    expect(server.requests.any((r) => r == 'GET /api/jobs'), isTrue);

    // Save from the list, then see it in محفوظاتي.
    await tester.tap(find.byTooltip('احفظ').first);
    await tester.pumpAndSettle();
    expect(server.saved, {1: 'saved'});
    await tapText(tester, 'محفوظاتي');
    expect(find.text('محاسب 1'), findsOneWidget);
    expect(find.text('محفوظة'), findsWidgets);

    // Details: apply buttons with the ready WhatsApp message.
    await tapText(tester, 'محاسب 1');
    expect(find.text('قدّم عالواتساب (الرسالة جاهزة)'), findsOneWidget);
    expect(find.textContaining('على قد شهادتك'), findsWidgets);
    expect(find.text('وين وصلت بهالوظيفة؟'), findsOneWidget);
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();

    await tapText(tester, 'حسابي');
    expect(find.text('سارة الأحمد'), findsOneWidget);
    await tapText(tester, 'تسجيل خروج');
    await tapText(tester, 'اطلع');
    expect(session.loggedIn, isFalse);
    expect(find.text('اعمل حساب مجاني'), findsOneWidget);
  });

  testWidgets('guest can browse, and is asked to sign up to save', (tester) async {
    final (server, _) = await boot(tester);
    await tapText(tester, 'تصفّح الوظائف بلا حساب');
    expect(find.text('محاسب 1'), findsOneWidget);
    expect(find.text('مناسبة إلك'), findsNothing);
    // Plain-language search shows what it understood, and a chip can be removed.
    await tester.enterText(find.byType(TextField).first, 'محاسب بدمشق دوام جزئي');
    await tester.pump(const Duration(milliseconds: 500));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(InputChip, 'دمشق'), findsOneWidget);
    expect(find.widgetWithText(InputChip, 'دوام جزئي'), findsOneWidget);
    await tester.tap(find.byTooltip('شيل «دمشق»'));
    await tester.pump(const Duration(milliseconds: 500));
    await tester.pumpAndSettle();
    expect(server.lastJobsQuery['q'], 'محاسب دوام جزئي');
    expect(find.widgetWithText(InputChip, 'دمشق'), findsNothing);

    await tester.tap(find.byTooltip('احفظ').first);
    await tester.pumpAndSettle();
    expect(find.text('عندي حساب'), findsOneWidget);
    expect(server.saved, isEmpty);
    await tapText(tester, 'عندي حساب');
    expect(find.text('أهلين فيك من جديد 👋'), findsOneWidget);
  });

  testWidgets('a shared job link opened at startup lands on that job, not lost to the splash screen', (tester) async {
    tester.binding.platformDispatcher.defaultRouteNameTestValue = '/j/7';
    addTearDown(tester.binding.platformDispatcher.clearDefaultRouteNameTestValue);
    final (server, _) = await boot(tester);
    expect(find.text('محاسب 7'), findsOneWidget);
    expect(find.text('قدّم عالواتساب (الرسالة جاهزة)'), findsOneWidget);
    expect(server.requests, contains('GET /api/jobs/7'));
  });

  testWidgets('alerts: prompt on the jobs list, turn on notifications, a tapped notification opens the job', (tester) async {
    final push = FakePush();
    final (server, session) = await boot(tester, push: push);
    server.users['a@b.co'] = {
      'password': 'Right-pass1',
      'public': {'id': 1, 'email': 'a@b.co', 'first_name': 'a', 'last_name': 'b', 'gender': 'male', 'email_verified': true, 'profile': {'educations': ['bachelor'], 'complete': true}},
    };
    await session.login('a@b.co', 'Right-pass1');
    await tester.pumpAndSettle();
    expect(find.text('بدك نخبرك أول ما تنزل وظيفة على قد شهادتك؟'), findsOneWidget);
    await tapText(tester, 'شغّل التنبيهات');
    expect(find.text('كيف بدك نخبرك؟'), findsOneWidget);
    await tapText(tester, '٨ الصبح');
    expect(server.alerts['daily_hour'], 8);
    await tapText(tester, 'شغّل الإشعارات');
    expect(server.devices, {push.token});
    expect(find.text('شغّالة على هالجهاز.'), findsOneWidget);
    await tapText(tester, 'فوراً');
    expect(server.alerts['mode'], 'instant');

    push.opened.add('/job/12');
    await tester.pumpAndSettle();
    expect(find.text('محاسب 12'), findsOneWidget);

    await session.logout(); // this phone stops getting the account's alerts
    expect(server.devices, isEmpty);
  });

  testWidgets('alerts: refused permission explains how to turn it on', (tester) async {
    final push = FakePush(allow: false);
    final (server, session) = await boot(tester, push: push);
    server.users['a@b.co'] = {
      'password': 'Right-pass1',
      'public': {'id': 1, 'email': 'a@b.co', 'first_name': 'a', 'last_name': 'b', 'gender': 'male', 'email_verified': true, 'profile': {'educations': ['bachelor'], 'complete': true}},
    };
    await session.login('a@b.co', 'Right-pass1');
    await tester.pumpAndSettle();
    await tapText(tester, 'لا هلق');
    expect(find.text('بدك نخبرك أول ما تنزل وظيفة على قد شهادتك؟'), findsNothing);
    await tapText(tester, 'حسابي');
    await tapText(tester, 'التنبيهات');
    await tapText(tester, 'شغّل الإشعارات');
    expect(find.textContaining('الإشعارات مسكّرة'), findsOneWidget);
    expect(server.devices, isEmpty);
  });

  testWidgets('the questions can be skipped, and the app opens in light mode', (tester) async {
    final (server, session) = await boot(tester);
    final ctx = tester.element(find.byType(Scaffold).first);
    expect(Theme.of(ctx).brightness, Brightness.light);
    server.users['new@b.co'] = {
      'password': 'Right-pass1',
      'public': {'id': 2, 'email': 'new@b.co', 'first_name': 'هبة', 'last_name': 'b', 'gender': 'female', 'email_verified': true, 'profile': null},
    };
    await session.login('new@b.co', 'Right-pass1');
    await tester.pumpAndSettle();
    expect(find.text('أهلين هبة!'), findsOneWidget);
    await tapText(tester, 'تخطّي');
    expect(session.status, SessionStatus.ready);
    expect(find.text('مناسبة إلك'), findsOneWidget);
    expect(server.lastJobsQuery.containsKey('edu'), isFalse); // nothing picked: every degree
  });

  testWidgets('a job card shows when it was posted and the deadline', (tester) async {
    await boot(tester);
    await tapText(tester, 'تصفّح الوظائف بلا حساب');
    expect(find.textContaining('نُشر'), findsWidgets);
    expect(find.textContaining('آخر موعد'), findsWidgets);
    expect(find.text('شركة الأمل'), findsWidgets);
  });

  testWidgets('job details: facts, sticky apply button, similar jobs that open', (tester) async {
    final (server, _) = await boot(tester);
    await tapText(tester, 'تصفّح الوظائف بلا حساب');
    await tester.tap(find.text('محاسب 1'));
    await tester.pumpAndSettle();
    expect(find.text('قدّم عالواتساب'), findsOneWidget);           // the bar at the bottom
    expect(find.text('الشهادة'), findsOneWidget);
    expect(server.requests, contains('GET /api/jobs/1/similar'));
    await tester.scrollUntilVisible(find.text('وظائف مشابهة'), 300, scrollable: find.byType(Scrollable).last);
    expect(find.text('محاسب مشابه 101'), findsOneWidget);
    await tester.ensureVisible(find.text('محاسب مشابه 101'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('محاسب مشابه 101'));
    await tester.pumpAndSettle();
    expect(server.requests, contains('GET /api/jobs/101'));
  });

  testWidgets('suggestions while typing; picking one searches it', (tester) async {
    final (server, _) = await boot(tester);
    await tapText(tester, 'تصفّح الوظائف بلا حساب');
    await tester.enterText(find.byType(TextField).first, 'مح');
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pumpAndSettle();
    expect(find.text('محاسب مالي'), findsOneWidget);
    expect(find.text('محامي'), findsOneWidget);
    await tester.tap(find.text('محاسب مالي'));
    await tester.pump(const Duration(milliseconds: 500));
    await tester.pumpAndSettle();
    expect(server.lastJobsQuery['q'], 'محاسب مالي');
    expect(find.text('محامي'), findsNothing); // the list closes

    // Enter right after typing: the list must not come back when the pending lookup finishes.
    await tester.enterText(find.byType(TextField).first, 'مح');
    await tester.testTextInput.receiveAction(TextInputAction.search);
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pumpAndSettle();
    expect(find.text('محامي'), findsNothing);
  });

  testWidgets('market pulse: numbers, Turkey, and a title opens its jobs', (tester) async {
    final (server, _) = await boot(tester);
    await tapText(tester, 'تصفّح الوظائف بلا حساب');
    await tester.tap(find.byTooltip('نبض السوق'));
    await tester.pumpAndSettle();
    expect(find.text('نبض السوق'), findsOneWidget);
    expect(find.text('محاسبة ومالية'), findsOneWidget);
    expect(find.text('محاسب · 12'), findsOneWidget);
    await tester.tap(find.text('تركيا'));
    await tester.pumpAndSettle();
    expect(find.text('مندوب مبيعات · 12'), findsOneWidget); // Turkey's numbers
    await tapText(tester, 'مندوب مبيعات · 12');
    await tester.pump(const Duration(milliseconds: 500));
    await tester.pumpAndSettle();
    expect(find.text('نبض السوق'), findsNothing); // back on the jobs list
    expect(server.lastJobsQuery['q'], 'مندوب مبيعات');
  });

  testWidgets('a week after applying, محفوظاتي offers a follow-up; «ما زبطت» closes it', (tester) async {
    final (server, session) = await boot(tester);
    server.users['f@x.co'] = {
      'password': 'Right-pass1',
      'public': {'id': 2, 'email': 'f@x.co', 'first_name': 'سارة', 'last_name': 'علي', 'gender': 'female', 'email_verified': true,
        'profile': {'educations': ['bachelor'], 'complete': true}},
    };
    server.saved[3] = 'applied';
    server.savedAt[3] = DateTime.now().subtract(const Duration(days: 9));
    server.saved[4] = 'applied'; // applied today: no reminder yet
    await session.login('f@x.co', 'Right-pass1');
    await tester.pumpAndSettle();
    await tester.tap(find.text('محفوظاتي').last);
    await tester.pumpAndSettle();
    expect(find.textContaining('صرلك 9 يوم قدّمت على «محاسب 3»'), findsOneWidget);
    expect(find.textContaining('«محاسب 4»'), findsNothing);
    expect(find.text('ابعت متابعة عالواتساب'), findsOneWidget);
    await tapText(tester, 'ما زبطت');
    expect(server.saved[3], 'rejected');
    expect(find.textContaining('صرلك 9 يوم'), findsNothing);
  });

  testWidgets('an employer posts a job without an account, sees it under review, and closes it', (tester) async {
    final (server, _) = await boot(tester);
    await tapText(tester, 'عندك شغل؟ انشر إعلان مجاناً');
    expect(find.text('انشر إعلان شغل مجاناً'), findsOneWidget);
    await tapText(tester, 'ابعت الإعلان للمراجعة');
    expect(find.text('لازم'), findsNWidgets(2)); // title and employer
    await tester.enterText(find.widgetWithText(TextFormField, 'شو الشغلة؟ *'), 'بائعة');
    await tester.enterText(find.widgetWithText(TextFormField, 'اسم الشركة أو المحل *'), 'محل الورد');
    await tapText(tester, 'ابعت الإعلان للمراجعة');
    expect(find.text('حط طريقة للتقديم: رقم، إيميل، أو رابط'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextFormField, 'رقم الموبايل'), '123');
    await tapText(tester, 'ابعت الإعلان للمراجعة');
    expect(find.textContaining('يبدأ بـ 09'), findsOneWidget); // the server's message
    await tester.enterText(find.widgetWithText(TextFormField, 'رقم الموبايل'), '0944123456');
    await tapText(tester, 'ابعت الإعلان للمراجعة');
    expect(find.text('وصلنا إعلانك ✓'), findsOneWidget);
    final post = server.posts.values.single;
    expect(post['title'], 'بائعة');
    expect(post['whatsapp'], isTrue);
    expect(post['country'], 'sy');
    await tapText(tester, 'تمام');
    expect(find.text('إعلاناتي'), findsOneWidget);
    expect(find.text('عم نراجعه'), findsOneWidget);
    await tapText(tester, 'لقيت حدا، سكّره');
    await tapText(tester, 'سكّره');
    expect(find.text('مسكّر'), findsOneWidget);
    expect(post['closed_at'], isNotNull);
  });

  testWidgets('wrong password shows the server message', (tester) async {
    final (server, _) = await boot(tester);
    server.users['a@b.co'] = {
      'password': 'Right-pass1',
      'public': {'id': 1, 'email': 'a@b.co', 'first_name': 'a', 'last_name': 'b', 'gender': 'male', 'email_verified': true, 'profile': {'educations': ['bachelor'], 'complete': true}},
    };
    await tapText(tester, 'عندي حساب، سجّل دخول');
    await tester.enterText(find.byType(TextFormField).at(0), 'a@b.co');
    await tester.enterText(find.byType(TextFormField).at(1), 'nope-nope');
    await tapText(tester, 'دخول');
    expect(find.text('الإيميل أو كلمة السر غلط'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField).at(1), 'Right-pass1');
    await tapText(tester, 'دخول');
    expect(find.text('مناسبة إلك'), findsOneWidget);
  });

  Map<String, dynamic> account(String email, {bool verified = true}) => {
        'password': 'Old-pass-2026',
        'public': {
          'id': 7, 'email': email, 'first_name': 'سارة', 'last_name': 'علي', 'gender': 'female', 'email_verified': verified,
          'profile': {'educations': <String>[], 'cities': <String>[], 'complete': true},
        },
      };

  testWidgets('email already registered: «نسيت كلمة السر» right there, the email carried over, a code typed in Arabic digits', (tester) async {
    final (server, session) = await boot(tester);
    server.users['sara@example.com'] = account('sara@example.com');
    await tapText(tester, 'اعمل حساب مجاني');
    expect(find.text('نسيت كلمة السر؟'), findsOneWidget);
    final fields = find.byType(TextFormField);
    await tester.enterText(fields.at(0), 'سارة');
    await tester.enterText(fields.at(1), 'علي');
    await tester.enterText(fields.at(2), 'sara@example.com');
    await tester.enterText(fields.at(3), 'Yasmin-2026');
    await tester.enterText(fields.at(4), 'Yasmin-2026');
    await tapText(tester, 'أنثى');
    await tester.tap(find.byType(Checkbox));
    await tapText(tester, 'اعمل الحساب');
    expect(find.text('سجّل دخول بهالإيميل'), findsOneWidget);
    await tapText(tester, 'نسيت كلمة السر؟');
    expect(find.text('sara@example.com'), findsWidgets);
    await tapText(tester, 'ابعتلي رمز');
    expect(server.resetMails, 1);
    expect(find.textContaining('رمز جديد بعد'), findsOneWidget); // one code a minute: count it down
    await tester.pump(const Duration(seconds: 61));
    await tapText(tester, 'ابعتلي رمز جديد');
    expect(server.resetMails, 2);
    expect(find.textContaining('رمز جديد بعد'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextFormField, 'الرمز'), '١٢٣ ٤٥٦');
    await tester.enterText(find.widgetWithText(TextFormField, 'كلمة السر الجديدة'), 'New-pass-2026');
    await tapText(tester, 'غيّر كلمة السر وادخل');
    expect(session.loggedIn, isTrue);
    expect(server.users['sara@example.com']!['password'], 'New-pass-2026');
    await tester.pumpAndSettle(const Duration(seconds: 5));
  });

  testWidgets('a ministry call lists a form for each governorate; the stage changed on the job shows in محفوظاتي', (tester) async {
    final (server, session) = await boot(tester);
    server.users['sara@example.com'] = account('sara@example.com');
    server.overrides[1] = {
      'places': [
        {'place': 'حلب', 'code': 'MD000101', 'count': 3, 'url': 'https://moad.gov.sy/recruitment/jobs/MD000101/apply'},
        {'place': 'حمص', 'code': 'MD000102', 'count': null, 'url': 'https://moad.gov.sy/recruitment/jobs/MD000102/apply'},
      ],
    };
    await session.login('sara@example.com', 'Old-pass-2026');
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('احفظ').first);
    await tester.pumpAndSettle();
    await tapText(tester, 'محفوظاتي');
    expect(find.text('محفوظة (1)'), findsOneWidget);
    await tapText(tester, 'محاسب 1');
    await tester.scrollUntilVisible(find.text('حمص'), 200, scrollable: find.byType(Scrollable).last);
    expect(find.text('قدّم حسب محافظتك'), findsOneWidget);
    expect(find.textContaining('المطلوب: 3', findRichText: true), findsOneWidget);
    await tapText(tester, 'قدّمت');
    expect(server.saved[1], 'applied');
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    expect(find.text('قدّمت (1)'), findsOneWidget);
    // pressing «قدّم» never moves a job back
    await session.setStage(1, 'interview');
    await session.markApplied(1);
    expect(server.saved[1], 'interview');
    await session.setStage(1, 'saved');
    await session.markApplied(1);
    expect(server.saved[1], 'applied');
    await tester.pumpAndSettle();
  });

  testWidgets('«عن بعد» is a place of its own in the filters', (tester) async {
    final (server, session) = await boot(tester);
    session.continueAsGuest();
    await tester.pumpAndSettle();
    await tapText(tester, 'فلترة');
    await tapText(tester, 'عن بعد');
    expect(find.text('كل المدن'), findsNothing);
    await tapText(tester, 'طبّق');
    expect(server.lastJobsQuery['country'], 'remote');
  });
}
