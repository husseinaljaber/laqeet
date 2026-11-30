import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';

import '../state/session.dart';
import '../widgets/common.dart';
import 'cv.dart';
import 'cv_pdf.dart';

/// Write the CV once; it stays on this phone and becomes an Arabic PDF to send with any application.
class CvScreen extends StatefulWidget {
  const CvScreen({super.key});

  @override
  State<CvScreen> createState() => _CvScreenState();
}

class _Field {
  const _Field(this.key, this.label, {this.hint, this.lines = 1, this.keyboard, this.ltr = false});
  final String key, label;
  final String? hint;
  final int lines;
  final TextInputType? keyboard;
  final bool ltr;
}

const _fields = [
  _Field('name', 'الاسم الكامل'),
  _Field('headline', 'شو بتشتغل؟', hint: 'مثلاً: محاسب، خبرة ٣ سنين'),
  _Field('phone', 'رقم الموبايل', keyboard: TextInputType.phone, ltr: true),
  _Field('email', 'الإيميل', keyboard: TextInputType.emailAddress, ltr: true),
  _Field('city', 'المدينة'),
  _Field('summary', 'نبذة عنك', hint: 'سطرين عن خبرتك وشو بتحب تشتغل', lines: 3),
  _Field('experience', 'الخبرة', hint: 'كل شغلة بسطر: محاسب - شركة كذا - ٢٠٢١ لـ ٢٠٢٤', lines: 4),
  _Field('education', 'التعليم', hint: 'كل شهادة بسطر: إجازة بالاقتصاد - جامعة دمشق - ٢٠٢٠', lines: 3),
  _Field('skills', 'المهارات', hint: 'افصل بينها بفاصلة: إكسل، محاسبة، خدمة زبائن'),
  _Field('languages', 'اللغات', hint: 'عربي، إنجليزي، تركي'),
  _Field('courses', 'دورات وشهادات', hint: 'كل دورة بسطر', lines: 3),
];

class _CvScreenState extends State<CvScreen> {
  final _c = {for (final f in _fields) f.key: TextEditingController()};
  bool _loading = true;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    var cv = await CvStore.load();
    if (cv == null && mounted) {
      // First time: start from the account's name and email.
      final u = context.read<Session>().user;
      if (u != null) cv = Cv(name: u.fullName, email: u.email, city: u.profile.cities.isEmpty ? '' : u.profile.cities.first);
    }
    final j = (cv ?? const Cv()).toJson();
    for (final e in _c.entries) {
      e.value.text = j[e.key] ?? '';
    }
    if (mounted) setState(() => _loading = false);
  }

  Cv get _cv => Cv.fromJson({for (final e in _c.entries) e.key: e.value.text.trim()});

  Future<void> _save({bool quiet = false}) async {
    await CvStore.save(_cv);
    if (!quiet && mounted) toast(context, 'انحفظت على موبايلك ✓');
  }

  Future<void> _share() async {
    final cv = _cv;
    if (cv.name.isEmpty || cv.phone.isEmpty) {
      toast(context, 'اكتب اسمك ورقمك عالأقل', error: true);
      return;
    }
    setState(() => _busy = true);
    try {
      await _save(quiet: true);
      await shareCv(cv);
    } catch (_) {
      if (mounted) toast(context, 'ما زبط نطلّع الملف، جرّب كمان مرة', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  void dispose() {
    for (final c in _c.values) {
      c.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('سيرتي الذاتية'), actions: [
        TextButton(onPressed: _loading ? null : _save, child: const Text('احفظ')),
      ]),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 120), children: [
              Card(
                color: t.colorScheme.secondaryContainer,
                child: Padding(
                  padding: const EdgeInsets.all(14),
                  child: Row(children: [
                    Icon(Icons.lock_outline, color: t.colorScheme.onSecondaryContainer),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text('سيرتك بتنحفظ على موبايلك بس، ما منبعتها لحدا. بتطلع PDF وبتبعتها إنت للشركة.',
                          style: TextStyle(color: t.colorScheme.onSecondaryContainer)),
                    ),
                  ]),
                ),
              ),
              const SizedBox(height: 12),
              for (final f in _fields) ...[
                TextField(
                  controller: _c[f.key],
                  keyboardType: f.lines > 1 ? TextInputType.multiline : f.keyboard,
                  textDirection: f.ltr ? TextDirection.ltr : null,
                  minLines: f.lines,
                  maxLines: f.lines == 1 ? 1 : 12,
                  decoration: InputDecoration(labelText: f.label, hintText: f.hint, alignLabelWithHint: f.lines > 1),
                  onEditingComplete: () => _save(quiet: true),
                ),
                const SizedBox(height: 12),
              ],
              TextButton.icon(
                icon: const Icon(Icons.delete_outline),
                label: const Text('امسح السيرة من الموبايل'),
                onPressed: () async {
                  if (!await confirm(context, 'تمسح سيرتك؟', 'رح تنمسح من هالموبايل.', 'امسح', danger: true)) return;
                  await CvStore.clear();
                  for (final c in _c.values) {
                    c.clear();
                  }
                  if (context.mounted) toast(context, 'انمسحت');
                },
              ),
            ]),
      bottomNavigationBar: _loading
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
                child: FilledButton.icon(
                  style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
                  icon: _busy
                      ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.picture_as_pdf_outlined),
                  label: const Text('طلّع PDF وابعته'),
                  onPressed: _busy ? null : _share,
                ),
              ),
            ),
    );
  }
}

/// Build the PDF and open the phone's share sheet (WhatsApp, email, Files…).
Future<void> shareCv(Cv cv, {String? text}) async {
  final bytes = await buildCvPdf(cv);
  await SharePlus.instance.share(ShareParams(
    files: [XFile.fromData(bytes, name: cvFileName(cv), mimeType: 'application/pdf')],
    fileNameOverrides: [cvFileName(cv)],
    text: text,
  ));
}
