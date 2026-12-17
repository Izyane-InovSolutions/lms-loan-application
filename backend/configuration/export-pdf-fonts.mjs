// Immutable standard-font widths/kerning used by pdf-lib's line wrapping.
import fs from 'node:fs'
import {fileURLToPath} from 'node:url'
import {Font, FontNames, Encodings} from '@pdf-lib/standard-fonts'
const fonts = Object.fromEntries(['Helvetica','HelveticaBold','TimesRoman','TimesRomanBold','TimesRomanItalic'].map(key => {
  const font=Font.load(FontNames[key]);
  return [font.FontName,{widths:font.CharWidths,kerning:font.KernPairXAmounts,ascender:font.Ascender,descender:font.Descender}]
}))
const text=JSON.stringify({encoding:Encodings.WinAnsi.unicodeMappings,fonts})+'\n'
const file=fileURLToPath(new URL('./pdf-fonts.json',import.meta.url))
if(process.argv.includes('--check')) {
  if(fs.readFileSync(file,'utf8').replace(/\r\n/g,'\n')!==text) throw new Error('PDF metrics differ from Node; regenerate them.')
} else fs.writeFileSync(file,text)
