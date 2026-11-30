import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:laqeet/cv/cv.dart';
import 'package:laqeet/cv/cv_pdf.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('lines and items drop bullets and blanks', () {
    expect(Cv.lines('- محاسب\n\n• مدقق\n  * مدير  '), ['محاسب', 'مدقق', 'مدير']);
    expect(Cv.items('إكسل، محاسبة,  خدمة زبائن\nتركي'), ['إكسل', 'محاسبة', 'خدمة زبائن', 'تركي']);
  });

  test('saved on the phone and read back', () async {
    SharedPreferences.setMockInitialValues({});
    expect(await CvStore.load(), isNull);
    await CvStore.save(const Cv(name: 'سارة', phone: '+963 944 000 000', skills: 'إكسل'));
    final cv = await CvStore.load();
    expect(cv!.name, 'سارة');
    expect(cv.skills, 'إكسل');
    expect(cv.isEmpty, isFalse);
    await CvStore.clear();
    expect(await CvStore.load(), isNull);
  });

  test('an Arabic PDF is made', () async {
    const cv = Cv(
      name: 'سارة أحمد',
      headline: 'محاسبة، خبرة ٣ سنين',
      phone: '+963 944 000 000',
      email: 'sara@example.com',
      city: 'دمشق',
      summary: 'محاسبة دقيقة بحب الأرقام والشغل المرتب.',
      experience: 'محاسبة - شركة النور - ٢٠٢١ لـ ٢٠٢٤\nمساعدة محاسب - مكتب الأمل - ٢٠٢٠',
      education: 'إجازة بالاقتصاد - جامعة دمشق - ٢٠٢٠',
      skills: 'إكسل، محاسبة، Excel',
      languages: 'عربي، إنجليزي',
      courses: 'دورة ICDL',
    );
    final bytes = await buildCvPdf(cv);
    expect(String.fromCharCodes(bytes.take(4)), '%PDF');
    expect(bytes.length, greaterThan(5000));
    expect(cvFileName(cv), 'CV-سارة-أحمد.pdf');
    final out = Platform.environment['CV_PDF_OUT'];
    if (out != null) File(out).writeAsBytesSync(bytes);
  });
}
