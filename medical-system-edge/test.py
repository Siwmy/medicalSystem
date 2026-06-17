import pandas as pd


def filter_csv(input_file, output_file):
    """
    读取CSV文件，删除Key列中值为 light_sensitivity_value 和 body_momentum 的所有行
    完全适配你的小米健康数据格式，修复所有报错
    """
    try:
        # 读取CSV文件，指定utf-8编码避免中文乱码
        df = pd.read_csv(input_file, encoding='utf-8-sig')

        # 打印所有列名，方便你核对（运行会在控制台输出所有列名）
        print("文件里所有的列名：")
        print(df.columns.tolist())

        # 【核心修复】你的列名是首字母大写 Key，不是小写 key
        target_col = 'Key'
        if target_col not in df.columns:
            print(f"\n错误：文件中没有找到名为 '{target_col}' 的列！")
            return

        # 需要全部删除的行对应的Value
        delete_list = ['light_sensitivity_value', 'body_momentum']

        print(f"\n原始数据总行数：{len(df)}")
        # 筛选：保留 不在删除列表里 的所有行
        df_filtered = df[~df[target_col].isin(delete_list)]

        # 保存处理后的新CSV，utf-8-sig编码保证Excel打开不乱码
        df_filtered.to_csv(output_file, index=False, encoding='utf-8-sig')

        # 打印处理结果
        print(f"过滤后剩余行数：{len(df_filtered)}")
        print(f"本次一共删除了 {len(df) - len(df_filtered)} 行数据")
        print(f"\n处理完成！新文件已保存至：\n{output_file}")

    except FileNotFoundError:
        print(f"错误：未找到文件！请检查路径：{input_file}")
    except Exception as e:
        print(f"程序运行出错：{str(e)}")


# ====================== 你的文件路径（已全部修复转义问题）======================
# 路径前面加 r 彻底解决 \U 转义报错
INPUT_FILE = r"C:\Users\29864\Desktop\云计算与边缘智能应用及原理\20260417_2713862223_MiFitness_hlth_center_fitness_data.csv"
OUTPUT_FILE = r"C:\Users\29864\Desktop\云计算与边缘智能应用及原理\处理完成_过滤后数据.csv"
# ================================================================================

if __name__ == "__main__":
    filter_csv(INPUT_FILE, OUTPUT_FILE)