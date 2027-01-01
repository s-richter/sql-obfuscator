-- Saved as Windows-1252, not UTF-8: Größe, Preis in €
SELECT k.Größe, k.Straße FROM dbo.Kunden AS k WHERE k.Ort = 'Köln' AND k.Währung = '€';
