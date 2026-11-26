// The search box (static/js/search.js): exact rent, postal code, surface, commune, references, links, free text.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseQuery, matchGroup, describe, foldText, namesOneAd } from '../static/js/search.js';

const M = (o = {}) => ({ key: `${o.source || 'bienici'}:${o.source_id || 'x1'}`, source: 'bienici', source_id: 'x1', rent: 1500, rent_cc: 1500, rent_hc: 1400, surface: 60, rooms: 3,
  city: 'Trappes', postal_code: '78190', title: 'Appartement 3 pièces', agency: 'Agence du Centre', address: null, ref: null, origin_id: null, code: null, url: null, ...o });
const G = (...members) => ({ key: members[0].key, l: { ...members[0] }, members, code: members[0].code });
const find = (q, groups, keys = null) => groups.filter(g => matchGroup(g, parseQuery(q), keys)).map(g => g.key);

const guyanc = G(M({ source: 'seloger', source_id: '99X9Z99EXE01', key: 'seloger:99X9Z99EXE01', rent: 1450, rent_cc: 1450, rent_hc: 1300, surface: 80.4, city: 'Guyancourt', postal_code: '78280',
  ref: 'EXE1-D00-0MO', code: 'k3f9zq', url: 'https://www.seloger.com/annonce/location/ile-de-france/yvelines-78/guyancourt-78280/99X9Z99EXE01', agency: "Agence Exemple" }),
  M({ source: 'pap', source_id: 'r990012345', key: 'pap:r990012345', rent: 1490, rent_cc: 1490, rent_hc: null, surface: 80, city: 'Guyancourt', postal_code: '78280', ref: 'G00/2345',
    url: 'https://www.pap.fr/annonces/appartement-guyancourt-78280-r990012345', code: 'p2p2p2' }));
const sgl = G(M({ source: 'bienici', source_id: 'mgc-ancien-SNI_0000_900655', key: 'bienici:mgc-ancien-SNI_0000_900655', rent: 1145, rent_cc: 1145, rent_hc: 1045, surface: 45,
  city: 'Saint-Germain-en-Laye', postal_code: '78100', title: 'Joli 2 pièces lumineux', url: 'https://www.bienici.com/annonce/mgc-ancien-SNI_0000_900655', code: 'ab12cd' }));
const lbc = G(M({ source: 'leboncoin', source_id: '3999000111', key: 'leboncoin:3999000111', rent: 2156, rent_cc: 2156, rent_hc: null, surface: 99, city: 'Le Vésinet', postal_code: '78110',
  ref: '9000374', url: 'https://www.leboncoin.fr/ad/locations/3999000111', code: 'zz99zz', title: "T4 près de l'église" }));
const jinka = G(M({ source: 'jinka', source_id: '109403625', key: 'jinka:109403625', rent: 1450.5, rent_cc: 1450.5, rent_hc: null, city: 'Trappes', postal_code: '78190',
  ref: 'L0000-000-L001', origin_id: null, url: 'https://www.jinka.fr/ad/00000000-0000-4000-8000-00000000e001', code: 'jj11kk', total_cost_month: 1600 }));
const ALL = [guyanc, sgl, lbc, jinka];

test('a bare number is an EXACT rent, never a part of one', () => {
  assert.deepEqual(find('1450', ALL), [guyanc.key]);
  assert.deepEqual(find('145', ALL), []);                         // 145 does not find 1450
  assert.deepEqual(find('1450€', ALL), [guyanc.key]);
  assert.deepEqual(find('1 450', ALL), [guyanc.key]);
  assert.deepEqual(find('1 450 €', ALL), [guyanc.key]);
  assert.deepEqual(find('1450 euros', ALL), [guyanc.key]);
  assert.deepEqual(find('€1450', ALL), [guyanc.key]);
});
test('any stated price of the flat counts: with charges, without, every publication; not the total cost', () => {
  assert.deepEqual(find('1300', ALL), [guyanc.key]);             // rent without charges
  assert.deepEqual(find('1490', ALL), [guyanc.key]);             // the other publication's price
  assert.deepEqual(find('1045', ALL), [sgl.key]);
  assert.deepEqual(find('1600', ALL), []);                        // estimated total cost: not a rent
  assert.deepEqual(find('1450,50', ALL), [jinka.key]);
  assert.deepEqual(find('1450,5 €', ALL), [jinka.key]);
});
test('5 digits: postal code (and a rent if one is equal)', () => {
  assert.deepEqual(find('78280', ALL), [guyanc.key]);
  assert.deepEqual(find('78190', ALL), [jinka.key]);
  assert.deepEqual(find('785', ALL), []);
});
test('surface: rounded and equal', () => {
  assert.deepEqual(find('80m2', ALL), [guyanc.key]);
  assert.deepEqual(find('80 m²', ALL), [guyanc.key]);
  assert.deepEqual(find('80 m2', ALL), [guyanc.key]);
  assert.deepEqual(find('8m2', ALL), []);
  assert.deepEqual(find('99m2 vesinet', ALL), [lbc.key]);
});
test('commune: case, accents, hyphens, word start, "st" for "saint"', () => {
  assert.deepEqual(find('guyanc', ALL), [guyanc.key]);
  assert.deepEqual(find('GUYANCOURT', ALL), [guyanc.key]);
  assert.deepEqual(find('saint germain', ALL), [sgl.key]);
  assert.deepEqual(find('saint-germain-en-laye', ALL), [sgl.key]);
  assert.deepEqual(find('st germain', ALL), [sgl.key]);
  assert.deepEqual(find('st-germain', ALL), [sgl.key]);
  assert.deepEqual(find('vesinet', ALL), [lbc.key]);
  assert.deepEqual(find('le vésinet', ALL), [lbc.key]);
});
test('references: site id, advertiser reference, short code with or without its prefix, exact number', () => {
  assert.deepEqual(find('99X9Z99EXE01', ALL), [guyanc.key]);
  assert.deepEqual(find('99x9z99', ALL), [guyanc.key]);          // a part, from 4 signs
  assert.deepEqual(find('EXE1-D00-0MO', ALL), [guyanc.key]);
  assert.deepEqual(find('exe1d00', ALL), [guyanc.key]);
  assert.deepEqual(find('G00/2345', ALL), [guyanc.key]);
  assert.deepEqual(find('SNI_0000_900655', ALL), [sgl.key]);
  assert.deepEqual(find('900655', ALL), []);        // a number: exact id only, not a part of one
  assert.deepEqual(find('L0000-000', ALL), [jinka.key]);
  assert.deepEqual(find('#a:k3f9zq', ALL), [guyanc.key]);
  assert.deepEqual(find('a:K3F9ZQ', ALL), [guyanc.key]);
  assert.deepEqual(find('k3f9zq', ALL), [guyanc.key]);
  assert.deepEqual(find('p2p2p2', ALL), [guyanc.key]);           // the code of another publication of the flat
  assert.deepEqual(find('3999000111', ALL), [lbc.key]);            // a number that is an id: found
  assert.deepEqual(find('9000374', ALL), [lbc.key]);               // the advertiser's reference, all digits
  assert.deepEqual(find('109403625', ALL), [jinka.key]);
  assert.deepEqual(find('#a:nope00', ALL), []);
});
test('a pasted link finds its ad', () => {
  assert.deepEqual(find('https://www.seloger.com/annonce/location/ile-de-france/yvelines-78/guyancourt-78280/99X9Z99EXE01', ALL), [guyanc.key]);
  assert.deepEqual(find('https://www.seloger.com/annonces/locations/appartement/guyancourt-78/99X9Z99EXE01.htm?projectType=2', ALL), [guyanc.key]);
  assert.deepEqual(find('https://www.pap.fr/annonces/appartement-guyancourt-78280-r990012345', ALL), [guyanc.key]);
  assert.deepEqual(find('www.leboncoin.fr/ad/locations/3999000111', ALL), [lbc.key]);
  assert.deepEqual(find('https://www.leboncoin.fr/locations/3999000111.htm', ALL), [lbc.key]);
  assert.deepEqual(find('https://www.jinka.fr/ad/00000000-0000-4000-8000-00000000e001/', ALL), [jinka.key]);
  assert.deepEqual(find('https://www.bienici.com/annonce/mgc-ancien-SNI_0000_900655?q=1', ALL), [sgl.key]);
  assert.deepEqual(find('https://www.leboncoin.fr/ad/locations/1111111111', ALL), []);
  assert.ok(namesOneAd(parseQuery('https://www.leboncoin.fr/ad/locations/3999000111')) && namesOneAd(parseQuery('#a:k3f9zq')) && !namesOneAd(parseQuery('1450')));
});
test('free text as before: title, agency; every word must match (AND)', () => {
  assert.deepEqual(find('lumineux', ALL), [sgl.key]);
  assert.deepEqual(find('agence exemple', ALL), [guyanc.key]);
  assert.deepEqual(find('eglise', ALL), [lbc.key]);
  assert.deepEqual(find('église T4', ALL), [lbc.key]);
  assert.deepEqual(find('appartement', ALL).length, 2);            // the default title of the fixtures
  assert.deepEqual(find('1450 guyancourt', ALL), [guyanc.key]);
  assert.deepEqual(find('1450 trappes', ALL), []);
  assert.deepEqual(find('', ALL).length, ALL.length);
  assert.deepEqual(find('   ', ALL).length, ALL.length);
});
test('the server (descriptions) answers per word: it completes the free words and the numbers, never a rent', () => {
  const words = new Map([['jardin', new Set([jinka.members[0].key])], ['1500', new Set()], ['1450', new Set()]]);
  assert.deepEqual(find('jardin', ALL, { words }), [jinka.key]);
  assert.deepEqual(find('jardin 1500', ALL, { words }), []);                          // 1500 is neither its rent nor in its text
  assert.deepEqual(find('jardin 1450,5', ALL, { words }), [jinka.key]);               // a rent matched here, a word there
  assert.deepEqual(find('1450 jardin', [...ALL], { words: new Map([['1450', new Set()], ['jardin', new Set([guyanc.members[1].key])]]) }), [guyanc.key]);
  assert.deepEqual(find('jardin', ALL, { keys: new Set([jinka.members[0].key]) }), [jinka.key]);       // an older server: keys only
  assert.equal(parseQuery('jardin 1 450 € 80 m² guyanc 90').text, 'jardin guyanc 90');
});
const txt = G(M({ source: 'pap', source_id: 'r1', key: 'pap:r1', rent: 1320, rent_cc: 1320, rent_hc: 1250, surface: 88, rooms: 3, city: 'Bezons', postal_code: '95870',
  title: 'T3 de 90m2, 2 chambres', description: 'Loyer affiché 1 450 € hors parking, à 1900 m du RER, lot 190' }));
const TXT = [...ALL, txt];
test('a bare number is also a whole number of the text, never a part of one', () => {
  assert.deepEqual(find('90', TXT), [txt.key]);                    // "90m2" in the title
  assert.deepEqual(find('1450', TXT), [guyanc.key, txt.key]);     // a rent, or "1 450" in the text
  assert.deepEqual(find('145', TXT), []);                          // neither the rent 1450 nor "1 450" of the text
  assert.deepEqual(find('1900', TXT), [txt.key]);
  assert.deepEqual(find('19', TXT), []);
  assert.deepEqual(find('190', TXT), [txt.key]);
  assert.deepEqual(find('2 chambres', TXT), [txt.key]);            // both words (AND)
  assert.deepEqual(find('3 chambres', TXT), []);                   // "t3" is no whole number
  assert.deepEqual(find('80m2', TXT), [guyanc.key]);              // "80m2" stays a surface
  const say = q => describe(parseQuery(q), TXT);
  assert.deepEqual(say('1450'), ['loyer = 1\u00a0450\u00a0€ ou « 1450 » dans le texte']);
  assert.deepEqual(say('90'), ['« 90 » dans le texte']);
  assert.deepEqual(say('95870'), ['code postal 95870']);
  assert.deepEqual(say('4242'), ['loyer = 4\u00a0242\u00a0€ ou « 4242 » dans le texte']);
  assert.deepEqual(describe(parseQuery('4242'), TXT, { words: new Map([['4242', new Set(['x:y'])]]) }), ['« 4242 » dans le texte']);
});
test('how the query was understood', () => {
  const say = q => describe(parseQuery(q), ALL);
  assert.deepEqual(say('1450'), ['loyer = 1 450 €']);
  assert.deepEqual(say('1 450 €'), ['loyer = 1 450 €']);
  assert.deepEqual(say('78280'), ['code postal 78280']);
  assert.deepEqual(say('guyanc'), ['ville : Guyancourt']);
  assert.deepEqual(say('80m2'), ['surface = 80 m²']);
  assert.deepEqual(say('3999000111'), ['référence 3999000111']);
  assert.deepEqual(say('EXE1-D00-0MO'), ['référence « EXE1-D00-0MO »']);
  assert.deepEqual(say('#a:k3f9zq'), ['annonce #a:k3f9zq']);
  assert.deepEqual(say('https://www.leboncoin.fr/ad/locations/3999000111'), ["lien d'annonce"]);
  assert.deepEqual(say('jardin calme guyanc'), ['texte « jardin calme »', 'ville : Guyancourt']);
  assert.deepEqual(say('st germain'), ['ville : Saint-Germain-en-Laye']);
  assert.deepEqual(say('3 pièces'), ['3 pièces']);
});
test('folding is the one of the server (dash/adapter.py fold)', () => {
  assert.equal(foldText("Cœur d'Île-de-France, 1er ÉTAGE"), 'coeur d ile de france 1er etage');
});
