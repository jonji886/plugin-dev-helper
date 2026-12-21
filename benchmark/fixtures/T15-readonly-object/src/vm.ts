export async function listWardrobeNames(): Promise<string[]> {
  const items = await IDP.DB.Methods.findWardrobeListAsync();
  return items.map((item) => {
    item.productName = String(item.productName).trim();
    return item.productName;
  });
}
