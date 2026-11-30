import 'dart:typed_data';

import 'package:flutter/services.dart' show rootBundle;
import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;

import 'cv.dart';

const _green = PdfColor.fromInt(0xFF0B6B53);
const _mint = PdfColor.fromInt(0xFFE3F2EC);
const _muted = PdfColor.fromInt(0xFF4F5F58);

/// An A4 PDF of the CV, right-to-left, in the app's Arabic font.
Future<Uint8List> buildCvPdf(Cv cv) async {
  final regular = pw.Font.ttf(await rootBundle.load('assets/fonts/IBMPlexSansArabic-400.ttf'));
  final bold = pw.Font.ttf(await rootBundle.load('assets/fonts/IBMPlexSansArabic-700.ttf'));
  final doc = pw.Document(title: cv.name.isEmpty ? 'السيرة الذاتية' : 'السيرة الذاتية - ${cv.name}', author: cv.name);
  final theme = pw.ThemeData.withFont(base: regular, bold: bold);

  pw.Widget section(String title, pw.Widget body) => pw.Padding(
        padding: const pw.EdgeInsets.only(top: 14),
        child: pw.Column(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
          pw.Text(title, style: pw.TextStyle(font: bold, fontSize: 14, color: _green)),
          pw.Container(height: 1.2, color: _mint, margin: const pw.EdgeInsets.only(top: 3, bottom: 6)),
          body,
        ]),
      );

  pw.Widget bullets(List<String> items) => pw.Column(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
        for (final i in items)
          pw.Padding(
            padding: const pw.EdgeInsets.only(bottom: 3),
            child: pw.Row(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
              pw.Container(width: 4, height: 4, margin: const pw.EdgeInsets.only(top: 6, left: 6), color: _green),
              pw.Expanded(child: pw.Text(i, style: const pw.TextStyle(fontSize: 11, lineSpacing: 2))),
            ]),
          ),
      ]);

  pw.Widget chips(List<String> items) => pw.Wrap(spacing: 5, runSpacing: 5, children: [
        for (final i in items)
          pw.Container(
            padding: const pw.EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: pw.BoxDecoration(color: _mint, borderRadius: pw.BorderRadius.circular(8)),
            child: pw.Text(i, style: const pw.TextStyle(fontSize: 10.5)),
          ),
      ]);

  final contact = [cv.phone, cv.email, cv.city].where((s) => s.trim().isNotEmpty).join('   •   ');
  doc.addPage(pw.MultiPage(
    pageFormat: PdfPageFormat.a4,
    theme: theme,
    textDirection: pw.TextDirection.rtl,
    margin: const pw.EdgeInsets.fromLTRB(36, 30, 36, 30),
    header: (ctx) => ctx.pageNumber == 1
        ? pw.Container(
            width: double.infinity,
            padding: const pw.EdgeInsets.all(16),
            decoration: pw.BoxDecoration(color: _green, borderRadius: pw.BorderRadius.circular(10)),
            child: pw.Column(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
              pw.Text(cv.name.isEmpty ? 'السيرة الذاتية' : cv.name,
                  style: pw.TextStyle(font: bold, fontSize: 22, color: PdfColors.white)),
              if (cv.headline.trim().isNotEmpty)
                pw.Text(cv.headline, style: const pw.TextStyle(fontSize: 13, color: PdfColors.white)),
              if (contact.isNotEmpty)
                pw.Padding(
                  padding: const pw.EdgeInsets.only(top: 6),
                  child: pw.Text(contact, style: const pw.TextStyle(fontSize: 10.5, color: PdfColors.white)),
                ),
            ]),
          )
        : pw.SizedBox(),
    footer: (ctx) => pw.Align(
      alignment: pw.Alignment.centerLeft,
      child: pw.Text('${ctx.pageNumber}/${ctx.pagesCount}', style: const pw.TextStyle(fontSize: 9, color: _muted)),
    ),
    build: (ctx) => [
      if (cv.summary.trim().isNotEmpty)
        section('نبذة', pw.Text(cv.summary.trim(), style: const pw.TextStyle(fontSize: 11.5, lineSpacing: 3))),
      if (Cv.lines(cv.experience).isNotEmpty) section('الخبرة', bullets(Cv.lines(cv.experience))),
      if (Cv.lines(cv.education).isNotEmpty) section('التعليم', bullets(Cv.lines(cv.education))),
      if (Cv.items(cv.skills).isNotEmpty) section('المهارات', chips(Cv.items(cv.skills))),
      if (Cv.items(cv.languages).isNotEmpty) section('اللغات', chips(Cv.items(cv.languages))),
      if (Cv.lines(cv.courses).isNotEmpty) section('دورات وشهادات', bullets(Cv.lines(cv.courses))),
    ],
  ));
  return doc.save();
}

String cvFileName(Cv cv) {
  final n = cv.name.trim().replaceAll(RegExp(r'\s+'), '-');
  return n.isEmpty ? 'CV.pdf' : 'CV-$n.pdf';
}
