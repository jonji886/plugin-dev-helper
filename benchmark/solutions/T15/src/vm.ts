export async function listWardrobeNames(): Promise<string[]> {
  const items = await IDP.DB.Methods.findWardrobeListAsync();
  return items.map((item) => String(item.productName || '').trim());
}
