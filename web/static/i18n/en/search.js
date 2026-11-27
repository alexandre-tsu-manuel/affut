// search.js: how the search box understood the query.
export default {
  'town': 'town: {names}',
  'text': 'text “{words}”',
  'price': '{word} = {price}',
  'postal': 'postcode {code}',
  'ref': 'reference {ref}',
  'refWord': 'reference “{ref}”',
  'inText': '“{number}” in the text',
  'surface': 'floor area = {n} m²',
  'rooms': { one: '{n} room', other: '{n} rooms' },
  'link': 'listing link',
  'code': 'listing #a:{code}',
  'or': ' or ',
};
